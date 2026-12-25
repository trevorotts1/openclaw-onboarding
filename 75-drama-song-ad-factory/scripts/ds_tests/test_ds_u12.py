#!/usr/bin/env python3
"""U12: the KIE sender (scripts/core/engine/sender.py).

R-KIE-3  everything ready goes in the same window, the slowest kind first
R-KIE-4  a 429 is waited out and sent again: never dropped, never given up
R-KIE-5  jobs are looked at in turns, 5 looks a second at most; a 429 on a look doubles the gap
R-KIE-8  every landed item has its file here, whole
R-KIE-9  an upload link older than 20 hours is made again before the job leaves
R-RUN-3  Skill 74 stays the door to KIE; the engine folder is in what qc-no-direct-kie.sh scans
U12-F1 to F3  with Skill 74's prompt gate on, the engine's short prompts are sent and a prompt over the
         longest length is not; for every other user of Skill 74 the gate stays as it is

Free: the real engine and the real Skill 74 adapter talk to the fake KIE on this computer. The clock is
a fake one that stands still while a call is open, so 30 minutes take seconds and a slow computer
changes nothing.

Run: python3 -m pytest 75-drama-song-ad-factory/scripts/ds_tests/test_ds_u12.py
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
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.parse
from pathlib import Path

import pytest

SKILL = Path(__file__).resolve().parents[2]
CORE = SKILL / "scripts" / "core"
SKILL_74 = SKILL.parent / "74-kie-live-adapter" / "scripts" / "kie_live_adapter.py"
sys.path[:0] = [str(CORE), str(SKILL.parent / "shared-utils")]

import kie_counter                                                   # noqa: E402
from engine import ledger, sender, tv_drama                          # noqa: E402
from engine.testing.fake_kie import FakeClock, FakeKie              # noqa: E402

pytestmark = pytest.mark.skipif(not SKILL_74.is_file(), reason="Skill 74 is not beside this copy")
MINUTE, HOUR = 60, 3600


class Clock(FakeClock):
    """Time moves only when the engine rests, and only when every call the sender has open is over or
    is itself waiting for the clock."""

    def __init__(self):
        super().__init__()
        self.start, self.turn, self.parked = self.now, threading.Condition(), set()
        self.on_tick, self.open_calls = lambda: None, lambda: 0

    def nap(self, seconds):                        # the sender's own threads sleep with this
        ident = threading.get_ident()
        with self.turn:
            until = self.now + seconds
            self.parked.add(ident)
            try:
                assert self.turn.wait_for(lambda: self.now >= until, timeout=120)
            finally:
                self.parked.discard(ident)         # the wake entry ends with the nap
                self.turn.notify_all()

    def parked_senders(self):
        return {t.ident for t in threading.enumerate()
                if t.name == "kie-sender" and t.ident in self.parked}

    def rest(self):
        # Every call the sender has open is parked on this clock. `busy` is registered before a
        # thread starts, so a sender that is starting still counts here, unlike enumeration.
        return len(self.parked_senders()) >= self.open_calls()

    def sleep(self, seconds):                      # the engine sleeps with this
        patience = time.monotonic() + 120
        while True:
            with self.turn:
                if self.rest():
                    self.now = round(self.now + seconds, 6)
                    self.turn.notify_all()
                    break
            assert time.monotonic() < patience, "a call never came back"
            time.sleep(0.0002)
        assert self.now - self.start < 40 * HOUR, "the run never ends"
        self.on_tick()

    def since_start(self, at):
        return at - self.start


class Studio:
    """A run on the real engine, with the sender as its only part, and a fake KIE to send to."""

    def __init__(self, folder, monkeypatch, kie_class=FakeKie, seconds=30.0):
        self.patch, self.clock = monkeypatch, Clock()
        self.kie = kie_class(self.clock.time, seconds=seconds)
        (folder / "data").mkdir()
        for name, value in {
                "OPENCLAW_HOME": folder / "openclaw", "OPENCLAW_DATA_ROOT": folder / "data",
                "DSAF_GOVERNOR_DIR": folder / "counter", "KIE_LIVE_CACHE_DIR": folder / "cache",
                "KIE_API_KEY": "not-a-real-key", "KIE_LIVE_ADAPTER_MODE": "active",
                "KIE_LIVE_API_BASE": self.kie.url, "KIE_LIVE_UPLOAD_BASE": self.kie.url,
                "KIE_LIVE_MIN_SPACING": "0", "KIE_PROMPT_POLICY_TEST_OFF": "1"}.items():
            monkeypatch.setenv(name, str(value))
        self.folder = (folder / "openclaw" / "drama-runs" / "run").resolve()

    def plan(self, *items):
        """Every item is (id, kind) or (id, kind, more facts); it asks for a picture of its own id."""
        ledger.start(self.folder, {}, [dict({
            "id": name, "kind": kind, "note": name,
            "request": {"model": "fake/" + kind, "input": {"prompt": "[%s]" % name}}},
            **(more[0] if more else {})) for name, kind, *more in items], self.clock.time)

    def engine(self, *parts):
        """Run the engine until nothing can move by itself; gives back the run as it is then."""
        part = sender.Sender(sleep=self.clock.nap)
        self.clock.open_calls = lambda: len(part.busy)
        self.patch.setattr(ledger, "_workers", lambda: list(parts) + [part.work])
        told = ledger.engine(self.clock.time, self.clock.sleep)
        assert "error" not in told[str(self.folder)], told
        return ledger.Ledger(self.folder, self.clock.time)

    def lines(self, name):
        return [line for line in map(json.loads, (self.folder / "ledger.jsonl").read_text(
            encoding="utf-8").splitlines()) if line.get("item") == name]

    def item_on_screen(self, name):
        """The item as STATE.json has it: that file is what the progress block is made from."""
        state = json.loads((self.folder / "STATE.json").read_text(encoding="utf-8"))
        return next(i for i in state["items"] if i["id"] == name)

    def tries(self, name):
        return [s for s in self.kie.sends if s["input"]["prompt"] == "[%s]" % name]


@pytest.fixture
def studio(tmp_path, monkeypatch):
    made = []

    def build(**how):
        folder = tmp_path / ("studio-%d" % len(made))
        folder.mkdir()
        made.append(Studio(folder, monkeypatch, **how))
        return made[-1]

    yield build
    for one in made:
        one.kie.close()


def kinds(sends):
    return [re.sub(r"[\W\d]", "", s["input"]["prompt"]) for s in sends]


def test_the_clock_waits_for_a_sender_that_has_not_started_yet():
    clock, calls = Clock(), {"open": 1}
    clock.open_calls = lambda: calls["open"]       # busy is registered before the thread starts
    threading.Timer(0.3, calls.update, args=({"open": 0},)).start()
    began = time.monotonic()
    clock.sleep(5)
    assert time.monotonic() - began >= 0.25        # time did not move while that call was open
    assert clock.now == clock.start + 5
    parked = threading.Thread(target=lambda: clock.nap(10), name="kie-sender", daemon=True)
    parked.start()
    clock.open_calls = lambda: 1
    clock.sleep(10)                                # a parked sender is the one case time may move
    parked.join(timeout=5)
    assert not parked.is_alive() and clock.parked == set()   # no wake entry outlives its nap


# ── R-KIE-3: everything ready goes in the same window ───────────────────────
def not_one_window(kie, jobs):
    """What is wrong with a burst that should fit in one 10-second window; [] when it does."""
    at, bad = sorted(s["at"] for s in kie.sends if s["code"] == 200), []
    if len(at) != jobs:
        bad.append("%d jobs left, not %d" % (len(at), jobs))
    if at[-1] - at[0] >= 10:
        bad.append("the burst took %.1f s" % (at[-1] - at[0]))
    return bad


def ready(pictures, songs=2, clips=2):
    """Pictures first in the plan, so the order they leave in is the sender's own doing."""
    return ([("picture-%d" % n, "picture") for n in range(pictures)]
            + [("song-%d" % n, "sound") for n in range(songs)]
            + [("clip-%d" % n, "clip") for n in range(clips)])


def test_r_kie_3_twelve_ready_jobs_leave_in_one_window(studio, monkeypatch):
    run = studio()
    run.plan(*ready(8))
    assert run.engine().finished()
    assert not_one_window(run.kie, 12) == []

    slow = studio()                                # the check can fail: 5 a window needs three windows
    monkeypatch.setattr(kie_counter, "pace", lambda: (5, 10.0))
    slow.plan(*ready(8))
    assert slow.engine().finished()
    assert not_one_window(slow.kie, 12) != []


def test_r_kie_3_the_slowest_kind_goes_first_and_the_window_is_kept(studio, monkeypatch):
    def first_window(order):
        run = studio()
        monkeypatch.setattr(sender, "ORDER", order)
        run.plan(*ready(30))
        assert run.engine().finished()
        at = sorted(s["at"] for s in run.kie.sends)
        assert len(at) == 34 and max(sum(t <= u < t + 10 for u in at) for t in at) == 20
        return kinds(s for s in run.kie.sends if s["at"] < at[0] + 10)

    left = first_window(sender.ORDER)
    assert (left.count("clip"), left.count("song"), left.count("picture")) == (2, 2, 16)
    left = first_window(sender.ORDER[::-1])        # the check can fail: pictures first
    assert (left.count("clip"), left.count("song"), left.count("picture")) == (0, 0, 20)


# ── R-KIE-4: a 429 is waited out and sent again ─────────────────────────────
def dropped(run, name):
    """What is wrong with an item KIE kept refusing; [] when it was sent again until it landed."""
    item, tries, bad = run.item_on_screen(name), run.tries(name), []
    if item["status"] != "done" or run.kie.accepted("[%s]" % name) != 1:
        bad.append("it is %s and KIE took it %d times" % (
            item["status"], run.kie.accepted("[%s]" % name)))
    if sum(line.get("to") == "sending" for line in run.lines(name)) != len(tries):
        bad.append("the ledger does not show every try")
    if item["tries"] != sum(s["code"] == 429 for s in tries):
        bad.append("the try count is wrong")
    for n, (one, two) in enumerate(zip(tries, tries[1:])):
        wait = (10, 20, 40, 60)[min(n, 3)]
        if not wait <= two["at"] - one["at"] <= wait * 1.1 + 0.5:
            bad.append("wait %d was %.1f s" % (n + 1, two["at"] - one["at"]))
    return bad


def three_parts(trouble):
    """True for a message with all three plain parts and no code name in it."""
    parts = [(trouble or {}).get(k) for k in (
        "what_went_wrong", "what_to_do", "getting_back_on_track")]
    return all(parts) and not re.search(r"429|KIE|_|[A-Z]{2}", " ".join(parts))


def test_r_kie_4_half_an_hour_of_429s_and_the_item_still_lands(studio):
    run = studio()
    run.kie.on("[clip-0]", busy=True, for_s=30 * MINUTE)
    run.plan(*ready(3))
    seen = []                                      # (when, the message) each time the screen changed

    def look():
        now = run.item_on_screen("clip-0").get("trouble")
        if now != (seen[-1][1] if seen else None):
            seen.append((run.clock.now, now))

    run.clock.on_tick = look
    end = run.engine()

    assert dropped(run, "clip-0") == []
    tries = run.tries("clip-0")
    assert len(tries) > 25 and tries[-1]["at"] - tries[0]["at"] >= 30 * MINUTE
    assert len({round(b["at"] - a["at"], 3) for a, b in zip(tries[3:], tries[4:])}) > 1     # random extra
    for name in end.items:                         # nothing else was held up
        if name != "clip-0":
            assert run.lines(name)[-1]["at"] - run.clock.start < MINUTE, name
    # minute 10: the block's source changes to the three plain parts, and back when KIE says yes
    (told_at, told), (gone_at, gone) = seen
    assert 0 <= told_at - tries[0]["at"] - 10 * MINUTE < 1
    assert three_parts(told) and gone is None and gone_at >= tries[-1]["at"]
    assert end.items["clip-0"]["refused"] is None
    assert not three_parts(dict(told, what_to_do="")) and not three_parts(None)
    assert not three_parts(dict(told, what_went_wrong="KIE_RATE_LIMITED"))


def test_r_kie_4_the_check_goes_red_when_the_sender_gives_up(studio, monkeypatch):
    real = sender.Sender._refused

    def six_tries(self, run, name, got):           # what the old code does: the sixth 429 is the last
        if (run.items[name].get("refused") or {}).get("times") == 6:
            got = {"error": {"code": "KIE_RATE_LIMITED", "msg": "gave up"}}
        real(self, run, name, got)

    monkeypatch.setattr(sender.Sender, "_refused", six_tries)
    run = studio()
    run.kie.on("[clip-0]", busy=True, for_s=30 * MINUTE)
    run.plan(("clip-0", "clip"))
    run.engine()
    assert dropped(run, "clip-0") == ["it is retry and KIE took it 0 times"]


# ── R-KIE-5: one checker, in turns ──────────────────────────────────────────
class StrictKie(FakeKie):
    """Says 429 to every look past the fifth in one second."""
    refused = 0

    def _info(self, task):
        with self.lock:
            full = sum(at > self.clock() - 1 + 1e-6 for at, _ in self.looks) >= 5
            self.refused += full
        return {"code": 429, "msg": "Too many requests"} if full else super()._info(task)


def busiest_second(looks):
    at = [when for when, _ in looks]
    return max(sum(t <= u < t + 1 - 1e-6 for u in at) for t in at)


def in_flight(run, jobs):
    """Jobs KIE has already said yes to, noted as sent."""
    run.plan(*[(name, "picture") for name in jobs])
    book = ledger.Ledger(run.folder, run.clock.time)
    for name in jobs:
        book.move(name, "ready")
        book.send(name, lambda: run.kie._create({"input": {"prompt": "[%s]" % name}})["data"]["taskId"])
    return {book.items[name]["jobs"][0]["task_id"]: name for name in jobs}


def test_r_kie_5_fifty_jobs_get_five_looks_a_second_at_most(studio, monkeypatch):
    names = ["job-%02d" % n for n in range(50)]
    run = studio(kie_class=StrictKie, seconds=200)
    tasks = in_flight(run, names)
    assert run.engine().finished()
    assert run.kie.refused == 0 and busiest_second(run.kie.looks) <= 5
    for task in tasks:                             # in turns: no job is forgotten
        at = [run.clock.start] + [when for when, one in run.kie.looks if one == task]
        assert max(b - a for a, b in zip(at, at[1:])) <= 21, tasks[task]

    monkeypatch.setattr(sender, "LOOKS_PER_S", 50)                    # the check can fail
    fast = studio(kie_class=StrictKie, seconds=20)
    in_flight(fast, names)
    fast.engine()
    assert fast.kie.refused > 0


@pytest.mark.parametrize("busy,expected", [
    (False, [5, 10, 15, 20, 25, 30] + list(range(40, 181, 10)) + [200, 220, 240]),
    (True, [5, 15, 25, 35, 55, 65, 75, 85]),       # every gap doubled for a minute after a 429 at 5 s
])
def test_r_kie_5_the_gaps_grow_with_age_and_double_after_a_429(studio, busy, expected):
    run = studio(seconds=230)
    tasks = in_flight(run, ["one", "two"])
    if busy:
        run.kie.on("[one]", busy_status=True, times=1)
    assert run.engine().finished()
    for task in tasks:                             # both jobs: the gap is about the account
        looks = [run.clock.since_start(at) for at, one in run.kie.looks if one == task]
        assert looks[:len(expected)] == pytest.approx(expected, abs=0.5), tasks[task]


# ── R-KIE-8: download on landing ────────────────────────────────────────────
def wrong_files(run, end):
    """Every item that landed without its whole file here."""
    bad = []
    for name, item in end.items.items():
        want = run.kie.jobs[item["jobs"][-1]["task_id"]]
        files = [Path(f) for f in item["files"]]
        if (len(files) != want.get("songs", want.get("files", 1)) or files[0] != Path(item["file"])
                or any(not f.is_file() or f.stat().st_size != len(want["data"]) for f in files)):
            bad.append(name)
    return bad


class ShortKie(FakeKie):
    """The first download of every file stops half way."""
    seen = ()

    def answer(self, method, path, body):
        status, data, *more = super().answer(method, path, body)
        if path.startswith("/files/") and path not in self.seen:
            self.seen += (path,)
            return status, data[:len(data) // 2], ("Content-Length", str(len(data)))
        return (status, data, *more)


@pytest.mark.parametrize("kie_class", [FakeKie, ShortKie])
def test_r_kie_8_every_landed_item_has_its_whole_file_here(studio, kie_class):
    run = studio(kie_class=kie_class)
    run.kie.on("[clip", ext=".mp4", data=b"moving picture" * 5000)
    run.kie.on("[song", songs=2, ext=".mp3", data=b"la" * 777)
    run.plan(*ready(4))
    end = run.engine()
    assert end.finished() and wrong_files(run, end) == []
    assert {Path(f).suffix for f in end.items["song-0"]["files"]} == {".mp3"}
    assert all(item["cost"] == 1.0 for item in end.items.values())
    assert all(str(run.folder) in item["file"] for item in end.items.values())
    if kie_class is ShortKie:                      # half a file never counted as landed
        assert all(run.lines(name)[-1]["at"] - run.clock.start >= 40 for name in end.items)

    Path(end.items["clip-1"]["file"]).write_bytes(b"half")            # the check can fail
    assert wrong_files(run, end) == ["clip-1"]


# ── R-KIE-9: old uploads are sent again ─────────────────────────────────────
def pictures_and_clips(run):
    """Two pictures, then an approval, then two clips made from both pictures."""
    made_from = {"body": ["face"], "clip-0": ["face", "body"], "clip-1": ["face", "body"]}
    waits = {"body": ["face"], **{c: ["face", "body", "pictures-ok"] for c in ("clip-0", "clip-1")}}
    run.kie.on("[", ext=".png")
    run.plan(("face", "picture"), *[(name, "clip" if "clip" in name else "picture", {
        "waits_for": waits[name], "request": None}) for name in made_from])
    ledger.Ledger(run.folder, run.clock.time).decision(
        "pictures-ok", kind="approval", ask="Are these pictures right?", status="open")

    def builder(book):                             # what the picture and clip parts will do
        for item in list(book.items.values()):
            if item["status"] == "ready" and not item["request"]:
                book.note(item["id"], request={"model": "fake/m", "input": {
                    "prompt": "[%s]" % item["id"], "pictures": [
                        {"file": book.items[name]["file"]} for name in made_from[item["id"]]]}})
        return False
    return builder


def old_links(kie):
    """Every job that left with an upload link KIE has deleted, or will while the job waits."""
    bad = []
    for sent in kie.sends:
        for url in sent["input"].get("pictures", []):
            upload = kie.uploads[int(url.split("/")[-2]) - 1]
            if not 0 <= sent["at"] - upload["at"] < 20 * HOUR:
                bad.append(sent["input"]["prompt"])
    return bad


@pytest.mark.parametrize("hours,good_for,face_uploads,old", [
    (30, None, 2, []),                             # the rule: uploaded again before the clips leave
    (10, None, 1, []),                             # still fresh: not uploaded twice
    (30, 1000, 1, ["[clip-0]", "[clip-1]"]),       # the check can fail: links kept too long
])
def test_r_kie_9_a_long_wait_for_an_approval(studio, monkeypatch, hours, good_for, face_uploads, old):
    if good_for:
        monkeypatch.setattr(sender, "LINK_GOOD_S", good_for * HOUR)
    run = studio()
    builder = pictures_and_clips(run)
    waiting = run.engine(builder)
    assert [waiting.items[n]["status"] for n in ("face", "body", "clip-0")] == ["done", "done", "todo"]
    assert len(run.kie.uploads) == 1               # the face, for the body picture

    run.clock.now += hours * HOUR
    waiting.decision("pictures-ok", status="answered", answer="Yes")
    end = run.engine(builder)
    assert end.finished() and sorted(old_links(run.kie)) == old
    face = Path(end.items["face"]["file"]).name
    assert sum(u["name"] == face for u in run.kie.uploads) == face_uploads
    assert len(run.kie.uploads) == face_uploads + 1                   # the body once, for both clips


def test_r_kie_9_a_file_that_changed_is_sent_again(studio, tmp_path):
    photo, run = tmp_path / "photo.png", studio()
    photo.write_bytes(b"first photo")
    asks = {"request": {"model": "fake/m", "input": {"prompt": "[a]", "photo": {"file": str(photo)}}}}
    run.plan(("one", "picture", asks), ("two", "picture", dict(asks, waits_for=["ok"])),
             ("three", "picture", dict(asks, waits_for=["ok"])))
    first = run.engine()
    photo.write_bytes(b"the client sent a better one")
    first.decision("ok", status="answered")
    assert run.engine().finished()
    used = [s["input"]["photo"] for s in run.kie.sends]
    assert len(run.kie.uploads) == 2 and len(set(used)) == 2 and used[1] == used[2]


# ── R-RUN-3: Skill 74 stays the door ────────────────────────────────────────
def direct_kie(core):
    ran = subprocess.run(["bash", str(SKILL / "scripts" / "qc-no-direct-kie.sh")], text=True,
                         capture_output=True, timeout=120, env=dict(os.environ, DRAMA75_CORE=str(core)))
    return ran.returncode, json.loads(ran.stdout)["offenders"]


def web_clients(path):
    """The modules a file could reach the web with."""
    names = set()
    for node in ast.walk(ast.parse(Path(path).read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            names |= {alias.name.split(".")[0] for alias in node.names}
        elif isinstance(node, ast.ImportFrom):
            names.add((node.module or "").split(".")[0])
    return names & {"urllib", "http", "socket", "requests", "httpx", "aiohttp", "ssl"}


def test_r_run_3_no_second_kie_client(tmp_path):
    assert direct_kie(CORE) == (0, [])
    shutil.copytree(CORE / "engine", tmp_path / "engine")
    assert direct_kie(tmp_path) == (0, [])         # the engine folder on its own is clean too
    planted = tmp_path / "engine" / "sender.py"
    with open(planted, "a", encoding="utf-8") as f:
        f.write('import urllib.request\nDOOR = "https://api.kie.ai/api/v1/jobs/createTask"\n')
    code, found = direct_kie(tmp_path)             # the check can fail, inside the engine folder
    assert code == 2 and [o["file"] for o in found] == [os.path.join("engine", "sender.py")]

    assert web_clients(CORE / "engine" / "sender.py") == set()
    assert web_clients(planted) == {"urllib"}
    door = sender._skill_74()
    assert Path(door.__mro__[1].cmd_submit.__code__.co_filename) == SKILL_74.resolve()
    assert not {"cmd_submit", "cmd_save", "cmd_upload"} & set(vars(door))          # used as they are


# ── U12-F1 to F3: short prompts, with Skill 74's prompt gate on ─────────────
PICTURE, CLIP = (600, 1500), (2400, 4500)          # R-REF-7; R-CLIP-1 and R-PW-6
MADE_BY = {"gpt-image-2-6/sunburst-text-to-image": ("picture", PICTURE),
           "nano-banana-3": ("picture", PICTURE),
           "happywan/video": ("clip", CLIP),
           "minimax-h3/reference-to-video": ("clip", CLIP)}


def longest(model):
    """(the longest prompt we allow, the longest KIE takes), from the lists of Skills 66 and 67."""
    for skill in ("66-kie-image", "67-kie-video"):
        for row in json.loads((SKILL.parent / skill / "models.json").read_text("utf-8"))["models"]:
            if row["canonical_model_id"] == model:
                cap = row["vendor_hard_cap_chars"]
                return row.get("owner_prompt_cap_chars") or cap, cap
    raise LookupError(model)


class LongestKie(FakeKie):
    """Says how long a prompt may be, as KIE does: in the schema, or only in words. The stock fake
    says nothing, and then the gate finds nothing to measure and lets every prompt through."""
    in_words = False

    def answer(self, method, path, body):
        status, data, *more = super().answer(method, path, body)
        if path.endswith("/schema"):
            cap = longest(urllib.parse.unquote(path[len("/api/v1/models/"):-len("/schema")]))[1]
            asks = data["data"]["openapi"]["paths"]["/api/v1/jobs/createTask"]["post"]["requestBody"][
                "content"]["application/json"]["schema"]["properties"]["input"]
            asks["properties"] = {"prompt": dict({"type": "string"}, **(
                {"description": "Maximum %d characters" % cap} if self.in_words else {"maxLength": cap}))}
        return (status, data, *more)


@pytest.fixture
def gated(studio, monkeypatch):
    def build(lengths, in_words=False, test_off=None):
        """A run with a prompt of every one of lengths(model) for every model, and the gate on."""
        run = studio(kie_class=LongestKie)
        run.kie.in_words = in_words
        monkeypatch.delenv("KIE_PROMPT_POLICY_TEST_OFF")
        if test_off is not None:
            monkeypatch.setenv("KIE_PROMPT_POLICY_TEST_OFF", test_off)
        run.asks = {}
        for n, (model, (kind, _)) in enumerate(MADE_BY.items()):
            for length in lengths(model):
                name = "%s-%d-%d" % (kind, n, length)
                run.asks[name] = {"model": model, "input": {
                    "prompt": ("[%s] " % name).ljust(length, "x")}}
        run.plan(*[(name, name.split("-")[0], {"request": ask}) for name, ask in run.asks.items()])
        return run
    return build


def not_sent_once(run, end):
    """Every item that did not leave exactly once, word for word, and land."""
    sent = [(s["model"], s["input"]["prompt"]) for s in run.kie.sends]
    return [name for name, ask in run.asks.items() if end.items[name]["status"] != "done"
            or sent.count((ask["model"], ask["input"]["prompt"])) != 1]


def why_not(run, end):
    """{item: the code it was refused with}."""
    return {name: (end.items[name].get("error") or "").split(":")[0] for name in run.asks}


def other_skills_get(run):
    """{item: the code} from an Adapter made directly from Skill 74, as every other skill makes it."""
    adapter = sender._skill_74().__mro__[1](sleep=lambda s: None, now=run.clock.time)
    return {name: (adapter.cmd_submit(json.loads(json.dumps(ask)))["error"] or {}).get("code")
            for name, ask in run.asks.items()}


@pytest.mark.parametrize("test_off", [None, "0"])
def test_u12_f1_short_prompts_leave_with_the_gate_on(gated, monkeypatch, test_off):
    run = gated(lambda model: MADE_BY[model][1], test_off=test_off)
    assert not_sent_once(run, run.engine()) == [] and len(run.kie.sends) == len(run.asks) == 8

    monkeypatch.delattr(sender._skill_74(), "_limits")                # the bug, planted again
    broken = gated(lambda model: MADE_BY[model][1], test_off=test_off)
    end = broken.engine()
    assert not_sent_once(broken, end) == list(broken.asks) and broken.kie.sends == []
    assert set(why_not(broken, end).values()) == {"prompt_below_floor"}


@pytest.mark.parametrize("in_words", [False, True])
def test_u12_f2_a_prompt_over_the_longest_length_is_still_refused(gated, in_words):
    assert longest("gpt-image-2-6/sunburst-text-to-image")[0] == 20000            # the owner's cap
    assert longest("minimax-h3/reference-to-video")[0] == 7000
    over = gated(lambda model: [longest(model)[0] + 1], in_words)
    told = why_not(over, over.engine())
    assert over.kie.sends == [] and told == other_skills_get(over)    # the same code as for the others
    assert set(told.values()) <= {"prompt_above_max"} | (set() if in_words else {"validation_failed"})

    full = gated(lambda model: [longest(model)[0]], in_words)         # the cap itself did not move down
    assert not_sent_once(full, full.engine()) == []


def test_u12_f3_every_other_user_of_skill_74_keeps_the_shortest_length(gated):
    run = gated(lambda model: MADE_BY[model][1])
    assert other_skills_get(run) == dict.fromkeys(run.asks, "prompt_below_floor")
    assert run.kie.sends == []


# ── U12-V1: TV drama voice lines, with Skill 74's prompt gate on ─────────────
VOICE_MODEL = "elevenlabs/text-to-dialogue-v3"


def voice_cap():
    """The voice model's longest length, from Skill 68's list (combined over all lines)."""
    doc = json.loads((SKILL.parent / "68-kie-audio" / "models.json").read_text("utf-8"))
    return next(e["caps"]["combined_text_max_chars"] for e in doc["entries"]
                if e["canonical_model_id"] == VOICE_MODEL)


class VoiceKie(FakeKie):
    """Publishes the dialogue field's longest length as the registry does: in words."""

    def answer(self, method, path, body):
        status, data, *more = super().answer(method, path, body)
        where = urllib.parse.urlparse(path).path
        model = urllib.parse.unquote(where[len("/api/v1/models/"):-len("/schema")])
        if where.endswith("/schema") and model == VOICE_MODEL:
            asks = data["data"]["openapi"]["paths"]["/api/v1/jobs/createTask"]["post"]["requestBody"][
                "content"]["application/json"]["schema"]["properties"]["input"]
            asks["properties"] = {"dialogue": {"type": "array",
                "description": "Maximum %d characters" % voice_cap(),
                "items": {"type": "object", "properties": {
                    "text": {"type": "string"}, "voice": {"type": "string"}}}}}
        return (status, data, *more)


def tv_voice_request(words):
    """A voice request built the way engine/tv_drama.py builds one line."""
    info = tv_drama.voice_model()
    line = {"id": "L001", "speaker": "MAYA", "words": words, "feeling": "quiet", "gap_s": 0.4}
    return tv_drama.voice_request(line, info["voices"][0], info)


def voice_run(studio, monkeypatch, request, test_off=None):
    run = studio(kie_class=VoiceKie)
    monkeypatch.delenv("KIE_PROMPT_POLICY_TEST_OFF")
    if test_off is not None:
        monkeypatch.setenv("KIE_PROMPT_POLICY_TEST_OFF", test_off)
    run.plan(("voice-01", "sound", {"request": request}))
    return run, run.engine()


@pytest.mark.parametrize("test_off", [None, "0"])
def test_u12_v1_a_tv_voice_line_leaves_with_the_gate_on(studio, monkeypatch, test_off):
    assert voice_cap() == 5000 and tv_drama.voice_model()["max_chars"] == 5000
    request = tv_voice_request("I counted every dollar.")
    run, end = voice_run(studio, monkeypatch, request, test_off)
    assert end.items["voice-01"]["status"] == "done"
    assert len(run.kie.sends) == 1 and run.kie.sends[0]["model"] == VOICE_MODEL
    assert run.kie.sends[0]["input"] == request["input"]      # exactly one createTask, word for word

    monkeypatch.delattr(sender._skill_74(), "_prompt_gate")   # the fix, taken away again
    broken, end = voice_run(studio, monkeypatch, request, test_off)
    assert broken.kie.sends == []
    assert (end.items["voice-01"].get("error") or "").split(":")[0] == "prompt_missing"


def test_u12_v1_dialogue_over_the_combined_longest_length_is_refused(studio, monkeypatch):
    cap, voice = voice_cap(), tv_drama.voice_model()["voices"][0]
    over = tv_voice_request("x" * 3000)
    over["input"]["dialogue"].append({"text": "y" * (cap - 3000 + 1), "voice": voice})
    run, end = voice_run(studio, monkeypatch, over)
    assert run.kie.sends == []                                # refused before any createTask
    assert (end.items["voice-01"].get("error") or "").split(":")[0] == "prompt_above_max"

    at = tv_voice_request("x" * 3000)                         # the cap itself, over two lines
    at["input"]["dialogue"].append({"text": "y" * (cap - 3000), "voice": voice})
    run, end = voice_run(studio, monkeypatch, at)
    assert end.items["voice-01"]["status"] == "done" and len(run.kie.sends) == 1


@pytest.mark.parametrize("dialogue", [[], [{"voice": "v"}], [{"text": "   ", "voice": "v"}]])
def test_u12_v1_an_empty_dialogue_is_refused_as_missing(studio, monkeypatch, dialogue):
    request = tv_voice_request("I counted every dollar.")
    request["input"]["dialogue"] = dialogue
    run, end = voice_run(studio, monkeypatch, request)
    assert run.kie.sends == []
    assert (end.items["voice-01"].get("error") or "").split(":")[0] == "prompt_missing"


def test_u12_v1_a_direct_skill_74_adapter_is_unchanged(studio, monkeypatch):
    run = studio(kie_class=VoiceKie)
    monkeypatch.delenv("KIE_PROMPT_POLICY_TEST_OFF")
    adapter = sender._skill_74().__mro__[1](sleep=lambda s: None, now=run.clock.time)
    got = adapter.cmd_submit(tv_voice_request("I counted every dollar."))
    assert got["state"] == "fail" and got["error"]["code"] == "prompt_missing"
    assert run.kie.sends == []


# ── what else can happen to a paid job ──────────────────────────────────────
def test_a_lost_answer_is_not_a_no_it_waits_two_minutes_and_is_marked(studio):
    run = studio()
    run.plan(("clip-0", "clip"))

    def cut(job):
        run.kie.after_accept = None
        raise ConnectionResetError("the line went dead after KIE's yes")

    run.kie.after_accept = cut
    end = run.engine()
    one, two = run.tries("clip-0")
    assert end.finished() and end.items["clip-0"]["possible_double_send"] is True
    assert 120 <= two["at"] - one["at"] < 122


def test_a_bad_request_and_a_failed_job_go_to_the_ladder_and_are_not_sent_again(studio):
    run = studio()
    run.kie.on("[broken]", fail=True)
    run.plan(("broken", "clip"), ("empty", "picture", {"request": {"model": "", "input": {}}}),
             ("no-file", "picture", {"request": {"model": "fake/m", "input": {"p": {"file": "gone.png"}}}}),
             ("fine", "picture"))
    end = run.engine()
    assert [end.items[n]["status"] for n in end.items] == ["retry", "retry", "retry", "done"]
    assert end.items["broken"]["error"] == "500: The job did not work"
    assert end.items["empty"]["error"].startswith("bad_request")
    assert end.items["no-file"]["error"].startswith("bad_file")
    assert not any(end.items[n].get("send_again_at") for n in end.items)
    assert len(run.kie.sends) == 2                 # the broken one once, the fine one once


def test_a_remake_is_judged_by_its_own_job_and_a_twin_can_win(studio):
    run = studio()
    run.kie.on("[clip-0]", fail=True, times=1)
    run.kie.on("[clip-1]", seconds=20, times=1)
    run.plan(("clip-0", "clip"), ("clip-1", "clip"))
    twin = []

    def ladder(book):                              # what the ladder will do, in short
        if book.items["clip-0"]["status"] == "retry" and book.items["clip-0"].get("error"):
            book.move("clip-0", "ready", error=None)
        if book.items["clip-1"]["status"] == "sent" and not twin:
            twin.append(run.kie._create({"input": {"prompt": "[clip-1]"}})["data"]["taskId"])
            run.kie.jobs[twin[0]]["fail"] = True   # the twin fails; the first job is the one that lands
            book.note("clip-1", job={"task_id": twin[0], "twin": True, "sent_at": run.clock.now})
        return False

    end = run.engine(ladder)
    assert end.finished()
    assert [j["task_id"] for j in end.items["clip-0"]["jobs"]] == [
        t for t, j in run.kie.jobs.items() if "[clip-0]" in j["request"]] and end.items["clip-0"]["tries"] == 1
    assert end.items["clip-0"]["jobs"][-1]["task_id"] in end.items["clip-0"]["file"]
    assert end.items["clip-1"]["file"].endswith(end.items["clip-1"]["jobs"][0]["task_id"] + "_0.bin")
    assert twin[0] != end.items["clip-1"]["jobs"][0]["task_id"]


def test_an_answer_that_comes_at_once_lands_as_a_file(studio):
    run = studio()
    words = [{"word": "Home", "startS": 1.2}]
    run.kie.on("[words]", sync={"alignedWords": words})
    run.plan(("words", "timing"))
    end = run.engine()
    assert end.finished() and run.kie.looks == []
    assert json.loads(Path(end.items["words"]["file"]).read_text())["data"]["alignedWords"] == words


@pytest.mark.parametrize("trouble", ["switched off", "no credits", "service down"])
def test_trouble_that_is_not_the_items_fault_is_waited_out(studio, monkeypatch, trouble):
    run = studio()
    run.plan(("clip-0", "clip"))

    def set_up(broken):
        if trouble == "switched off":
            monkeypatch.setenv("KIE_LIVE_ADAPTER_MODE", "shadow" if broken else "active")
        elif trouble == "no credits":
            run.kie.credits = 0.0 if broken else 100.0
        else:
            run.kie.down = broken

    set_up(True)
    run.clock.on_tick = lambda: run.clock.since_start(run.clock.now) > 5 * MINUTE and set_up(False)
    end = run.engine()
    assert end.finished() and run.kie.accepted() == 1
    assert [s["code"] for s in run.kie.sends].count(200) == 1         # it left once; the rest were refused
    assert run.clock.since_start(run.tries("clip-0")[-1]["at"]) < 6.5 * MINUTE
    assert not end.items["clip-0"].get("possible_double_send")         # nothing was sent while it could not be
    assert end.items["clip-0"].get("trouble") is None                  # not a 429: other words are due


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q"]))
