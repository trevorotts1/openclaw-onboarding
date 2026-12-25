#!/usr/bin/env python3
"""U15a: the engine's silent keep-alive. R-LIVE-1, R-LIVE-2, R-POP-3, R-ENG-1.

Free: a scratch computer with a fresh copy of the skill, stand-ins for launchctl and crontab, the
fake KIE, and a fake studio. No real timer is loaded, read or changed.
The part each test plays for the computer is firing the timer: it reads the entry the installer
left (the LaunchAgent, or the crontab line) and runs exactly that, with only that environment.
Run: python3 -m pytest 75-drama-song-ad-factory/scripts/ds_tests/test_ds_u15a.py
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
import http.server
import json
import os
import plistlib
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

SKILL = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(SKILL / "scripts" / "core"))

from engine import planner                                           # noqa: E402
from engine.testing.fake_kie import FakeKie                          # noqa: E402

LABEL = "com.blackceo.drama-studio.engine"
#: A TV drama the client wants to see the script of: one approval, then to the end.
ORDER = {"video": "tv", "length_s": 60, "longest_clip_s": 45, "takes_per_clip": 1,
         "characters": 1, "places": 1, "products": 0, "see": ["script"], "music": False}
ASK = "Here is the story and the words. Good to go?"

#: The engine's parts for these tests: the writers, the sender and the decisions are other units.
#: One file with a work() in the engine folder is how every part is added.
PART = '''
import json, urllib.request
from . import ledger


def call(path, body=None):
    url = (ledger.run_root() / "fake-kie").read_text()
    ask = urllib.request.Request(url + path, body and json.dumps(body).encode())
    return json.loads(urllib.request.urlopen(ask, timeout=10).read()).get("data") or {}


def work(run):
    with open(ledger.run_root() / "turns", "a") as f:
        f.write(run.folder.name + "\\n")
    scripts = [i for name, i in run.items.items() if name.startswith("script-")]
    asked = run.decisions.get("script-ok")
    if "script" in run.order["see"] and not asked and all(i["status"] == "done" for i in scripts):
        run.decision("script-ok", kind="approval", ask=%r, status="open")
    if asked and asked["status"] == "open" and (run.folder / "answer").exists():
        run.decision("script-ok", status="answered", answer=(run.folder / "answer").read_text())
    busy = False
    for name, item in list(run.items.items()):
        if item["status"] == "ready" and item["kind"] in ledger.KIE_KINDS:
            run.send(name, lambda: call("/api/v1/jobs/createTask",
                                        {"model": "fake", "input": {"item": name}})["taskId"])
            busy = True
        elif item["status"] == "sent":
            task = item["jobs"][-1]["task_id"]
            if call("/api/v1/jobs/recordInfo?taskId=" + task)["state"] == "success":
                run.land(name)
            busy = True
        elif item["kind"] == "text" and item["status"] == "todo" and run.can_start(item):
            run.move(name, "writing")
            run.land(name)
            busy = True
        elif item["status"] == "ready":
            made = run.folder / "video.mp4" if item["kind"] == "join" else None
            if made:
                made.write_bytes(b"the finished video")
            run.land(name, file=made)
            busy = True
    return busy
''' % ASK

#: In front of the copy's factory.py: the interview (U18) and the switch that hands a locked-in order
#: to the engine (U40) are not on main yet. This is those two, and nothing else of factory.py changes.
#: Only when it is run as a program: the engine may import factory.py while it holds the lock plan() needs.
LOCK_IN = '''import json, sys
if __name__ == "__main__" and sys.argv[1:2] == ["card"]:
    if "yes" in sys.argv:
        from pathlib import Path
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
        from engine import planner
        planner.plan(sys.argv[sys.argv.index("--run-dir") + 1], %r)
    print(json.dumps({"done": "yes" in sys.argv, "question_id": None}))
    sys.exit(0)
''' % (dict(ORDER, see=[]),)

LAUNCHCTL = '''#!/bin/sh
echo "$*" >> "%(at)s/launchctl.log"
case "$1" in
  bootstrap) cp "$3" "%(at)s/loaded" ;;
  bootout)   rm -f "%(at)s/loaded" ;;
  print)     [ -f "%(at)s/loaded" ] ;;
esac
'''
CRONTAB = '''#!/bin/sh
if [ -f "%(at)s/crontab-broken" ]; then echo "permission denied" >&2; exit 1; fi
case "$1" in
  -l) [ -f "%(at)s/crontab" ] || { echo "no crontab for you" >&2; exit 1; }; cat "%(at)s/crontab" ;;
  -)  cat > "%(at)s/crontab.new"; mv "%(at)s/crontab.new" "%(at)s/crontab" ;;
esac
'''
#: The old keep-alive is a job of the openclaw command.
OPENCLAW = '''#!/bin/sh
case "$*" in
  "cron rm --help") exit 0 ;;
  "cron list --json") [ -f "%(at)s/old-job" ] && echo '[{"name":"skill75-keepalive"}]' || echo '[]' ;;
  "cron rm --name skill75-keepalive") rm -f "%(at)s/old-job" ;;
  *) exit 1 ;;
esac
'''


def script(path, text):
    path.write_text(text, encoding="utf-8")
    path.chmod(0o755)
    return path


def wait_for(true, seconds=60):
    until = time.monotonic() + seconds
    while time.monotonic() < until:
        if true():
            return True
        time.sleep(0.05)
    return False


def swapped(path, *swaps):
    """The text of a shipped script with the lines that pin it to a real account pointed at the
    scratch one. A line that is not there any more fails here."""
    text = path.read_text(encoding="utf-8")
    for old, new in swaps:
        assert text.count(old) == 1, old
        text = text.replace(old, new)
    return text


class Computer:
    def __init__(self, at, skill, kind):
        self.at, self.skill, self.kind = at, skill, kind
        self.timers = skill / "timer-artifacts"
        self.user = subprocess.run(["id", "-un"], capture_output=True, text=True).stdout.strip()
        self.home = at / "homes" / self.user
        self.runs = self.home / ".openclaw" / "drama-runs"
        self.agent = self.home / "Library" / "LaunchAgents" / (LABEL + ".plist")
        self.runs.mkdir(parents=True)
        (at / "bin").mkdir()
        for name, text in (("launchctl", LAUNCHCTL), ("crontab", CRONTAB), ("openclaw", OPENCLAW),
                           ("pgrep", '#!/bin/sh\n[ ! -f "%(at)s/cron-is-off" ]\n'),
                           ("uname", "#!/bin/sh\necho %s\n" % ("Darwin" if kind == "mac"
                                                              else "Linux"))):
            script(at / "bin" / name, text.replace("%(at)s", str(at)))
        #: what keeps every python the entry starts away from the real network
        self.guard = dict({k: os.environ[k] for k in ("PYTHONPATH", "S75_ISOLATION_FILE")},
                          S75_ISOLATION_ATTEMPT_LOG=str(at / "went-online"))

    def run(self, name, *args, **env):
        """Somebody at the keyboard runs one of the timer scripts."""
        return subprocess.run(
            ["bash", str(self.timers / name)] + list(args), capture_output=True, text=True,
            timeout=120, env=dict(self.guard, HOME=str(self.home), USER=self.user, PATH="%s:%s" % (
                self.at / "bin", os.environ["PATH"]), **env))

    def switch_on(self):
        done = self.run("install-keep-alive.sh", "--apply")
        assert done.returncode == 0, done.stderr
        return done.stdout

    def entry(self):
        """What this computer's timer would run: (argv, environment, seconds between two runs)."""
        if self.kind == "mac":                     # after a restart launchd reads the file again
            job = plistlib.loads(self.agent.read_bytes())
            assert job["RunAtLoad"] is True and "KeepAlive" not in job
            return job["ProgramArguments"], job["EnvironmentVariables"], job["StartInterval"]
        line, = [x for x in self.crontab() if x.endswith("# drama-studio-engine")]
        assert line.startswith("* * * * * ")
        return (["/bin/sh", "-c", line[len("* * * * * "):]],
                {"HOME": str(self.home), "PATH": "/usr/bin:/bin"}, 60)

    def crontab(self):
        path = self.at / "crontab"
        return path.read_text().splitlines() if path.exists() else []

    def fire(self, only=None):
        """The timer goes off. No session, no terminal, nothing of ours in the environment.
        `only`: a folder that is the whole PATH."""
        argv, env, _ = self.entry()
        if only:
            env = dict(env, PATH=str(only))
            argv = [re.sub(r'PATH="[^"]*"', 'PATH="%s"' % only, part) for part in argv]
        with open(self.at / "said", "ab") as said:
            return subprocess.Popen(argv, env=dict(env, **self.guard), cwd="/",
                                    stdin=subprocess.DEVNULL, stdout=said, stderr=said,
                                    start_new_session=True)

    def tick(self):
        assert self.fire().wait(120) == 0, self.log()

    def log(self):
        path = self.runs / "keep-alive.log"
        return path.read_text() if path.exists() else ""

    def order(self, name, order=ORDER):
        """The client tapped "Lock it in": the whole list is written, and nothing is running."""
        planner.plan(self.runs / name, order)
        return self.runs / name

    def quiet(self):
        """It said nothing and nothing tried to leave this computer."""
        said = self.at / "said"
        return not (said.exists() and said.read_bytes()) and not (self.at / "went-online").exists()


@pytest.fixture(scope="module")
def installed(tmp_path_factory):
    """A clean install: the skill freshly copied. Of the engine only U09's part is kept, because
    the other units' parts talk to the real services and have tests of their own."""
    skill = tmp_path_factory.mktemp("clean") / "skills" / SKILL.name
    shutil.copytree(SKILL, skill, ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache"))
    engine = skill / "scripts" / "core" / "engine"
    for part in engine.glob("*.py"):
        if part.stem not in ("__init__", "ledger", "planner"):
            part.unlink()
    (engine / "test_part.py").write_text(PART, encoding="utf-8")
    factory = skill / "scripts" / "core" / "intake_preflight" / "factory.py"
    factory.write_text(LOCK_IN + factory.read_text(encoding="utf-8"), encoding="utf-8")
    look = skill.parent / "74-kie-live-adapter" / "scripts" / "refresh_model_lists.py"
    look.parent.mkdir(parents=True)                # Skill 74's look for new models (U07)
    look.write_text("import os\nopen(os.path.join(os.environ['OPENCLAW_HOME'], 'looked'), 'a')"
                    ".write('x')\n", encoding="utf-8")
    return skill


@pytest.fixture
def computer(tmp_path, installed, monkeypatch, request):
    here = Computer(tmp_path, installed, getattr(request, "param", "container"))
    monkeypatch.setenv("OPENCLAW_HOME", str(here.runs.parent))       # for order(), in this process
    return here


both = pytest.mark.parametrize("computer", ["mac", "container"], indirect=True)


@pytest.fixture
def kie(computer):
    with FakeKie() as fake:
        (computer.runs / "fake-kie").write_text(fake.url)
        yield fake


def state(run):
    return json.loads((run / "STATE.json").read_text(encoding="utf-8"))


def lines(run):
    return (run / "ledger.jsonl").read_text(encoding="utf-8").splitlines()


def everything_once(run, kie):
    """The run is delivered and no job was paid for twice."""
    assert state(run)["next"] == "Everything is done. Your video is ready."
    assert (run / "video.mp4").read_bytes() == b"the finished video"
    paid = [i["id"] for i in state(run)["items"] if i["jobs"]]
    assert len(paid) == len(kie.jobs) > 1
    assert all(kie.accepted('"item": "%s"' % name) == 1 for name in paid)


# ── R-LIVE-1: a run moves again within 2 minutes of a restart, with no session open ──

def moves_again(computer, run, seconds):
    """Seconds from the timer going off to the run's next step, or None."""
    before, began = len(lines(run)), time.monotonic()
    fired = computer.fire()
    moved = wait_for(lambda: len(lines(run)) > before, seconds)
    took = time.monotonic() - began
    assert fired.wait(120) == 0, computer.log()
    return took if moved else None


def killed_half_way(computer, kie):
    """A run with jobs out at KIE, and every process of it killed."""
    kie.seconds = 3600
    run = computer.order("half-way", dict(ORDER, see=[]))
    engine = computer.fire()

    def settled():                                 # its jobs are out, and it only waits for KIE
        before = lines(run)
        time.sleep(0.5)
        return kie.jobs and lines(run) == before and not any(
            i["status"] == "sending" for i in state(run)["items"])
    assert wait_for(settled), computer.log()
    os.killpg(engine.pid, signal.SIGKILL)
    engine.wait(20)
    for job in kie.jobs.values():                  # KIE finished them while nobody was looking
        job["ready_at"] = 0
    kie.seconds = 0
    left = lines(run)
    time.sleep(0.5)
    assert lines(run) == left                      # nothing is alive to move it
    return run


@both
def test_r_live_1_after_a_restart_the_run_moves_again_within_two_minutes(computer, kie):
    computer.switch_on()
    run = killed_half_way(computer, kie)
    took = moves_again(computer, run, 60)
    # the longest wait: the timer had just gone off when everything was killed
    assert took is not None and computer.entry()[2] + took < 120
    everything_once(run, kie)
    assert computer.quiet()


def test_r_live_1_goes_red_when_the_timer_does_not_resume_the_engine(computer, kie):
    computer.switch_on()
    run = killed_half_way(computer, kie)
    tick = computer.at / "tick.sh"
    tick.write_text(swapped(computer.timers / "keep-alive.sh",
                            ('factory.py" resume --all', 'factory.py" resume --help')).replace(
                                '$(dirname "$0")', str(computer.timers)))
    cron = computer.at / "crontab"
    cron.write_text(cron.read_text().replace(str(computer.timers / "keep-alive.sh"), str(tick)))
    assert moves_again(computer, run, 3) is None


# ── R-LIVE-2: idle, 100 ticks, no network call, each under 0.2 seconds ──────

def idle_ticks(computer, count=100):
    """(the slowest tick in seconds, every program a tick started). The PATH holds only traps: a
    tick that starts no program and is a plain shell script has no way onto the network."""
    traps = computer.at / "traps"
    traps.mkdir(exist_ok=True)
    started = computer.at / "started"
    for name in ("python3", "curl", "wget", "nc", "node", "openclaw", "claude", "launchctl", "ssh"):
        script(traps / name, '#!/bin/sh\necho "%s $*" >> "%s"\n' % (name, started))

    def seconds():
        began = time.perf_counter()
        assert computer.fire(only=traps).wait(30) == 0
        return time.perf_counter() - began
    slowest = 0
    for n in range(count):
        if n == count // 2:                               # first no run ever, then the last run is done
            (computer.runs / "open-runs.json").write_text("[]\n")
        took = seconds()
        if took >= 0.2:                            # a busy test computer is not a slow tick
            took = min(took, seconds(), seconds())
        slowest = max(slowest, took)
    return slowest, started.read_text().splitlines() if started.exists() else []


@both
def test_r_live_2_a_hundred_idle_ticks_are_silent_offline_and_quick(computer, kie, studio):
    studio.pair(computer)                          # it could call the studio, and must not
    computer.switch_on()
    slowest, started = idle_ticks(computer)
    assert started == [] and studio.seen == [] and kie.sends == [] and computer.quiet()
    assert slowest < 0.2
    assert not (computer.runs.parent / "looked").exists() and computer.log() == ""


@pytest.mark.parametrize("planted, caught", [
    ("curl -s https://example.invalid", lambda slowest, started: len(started) >= 4),
    ("/bin/sleep 0.21", lambda slowest, started: slowest >= 0.2)])
def test_r_live_2_goes_red_when_an_idle_tick_calls_out_or_is_slow(computer, planted, caught):
    computer.switch_on()
    tick = computer.at / "tick.sh"
    tick.write_text(swapped(computer.timers / "keep-alive.sh", ("set -u\n", "set -u\n%s\n" % planted)))
    cron = computer.at / "crontab"
    cron.write_text(cron.read_text().replace(str(computer.timers / "keep-alive.sh"), str(tick)))
    assert caught(*idle_ticks(computer, 4))


def test_a_damaged_list_of_open_runs_is_not_taken_for_an_empty_one(computer, kie):
    computer.switch_on()
    run = computer.order("still-here", dict(ORDER, see=[]))
    (computer.runs / "open-runs.json").write_text("")                # a power cut
    computer.tick()
    everything_once(run, kie)


# ── R-POP-3: a waiting order is still never lost ────────────────────────────

class Studio:
    """The part of the studio service the order bridge talks to, with one order waiting."""

    def __init__(self):
        self.seen, self.line = [], 'DRAMA_ORDER r_waiting01 "Spring Sale"'
        studio = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                self.rfile.read(int(self.headers.get("content-length") or 0))
                studio.seen.append(self.path)
                out = {"ok": True, "line": studio.line}
                if self.path.endswith("/orders/r_waiting01/state"):
                    studio.line = None             # claimed: it is not in the inbox any more
                elif self.path.endswith("/orders/r_waiting01"):
                    out["order"] = {"order_id": "r_waiting01", "client_id": "c-1",
                                    "title": "Spring Sale", "replies": ["yes"]}
                body = json.dumps(out).encode()
                self.send_response(200)
                self.send_header("content-length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            do_GET = do_POST

            def log_message(self, *args):
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = "http://127.0.0.1:%d" % self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, args=(0.05,), daemon=True).start()

    def pair(self, computer):
        folder = computer.home / ".drama-studio"
        folder.mkdir()
        for name, text in (("machine.key", "not-a-real-key"), ("machine.url", self.url)):
            (folder / name).write_text(text + "\n")
            (folder / name).chmod(0o600)


@pytest.fixture
def studio():
    service = Studio()
    yield service
    service.server.shutdown()
    service.server.server_close()


def bridge_every(computer, platform, root):
    """How often the order bridge looks for a new order here, read from the entry it would get."""
    user, home = {"mac": (computer.user, "/" + "Users/" + computer.user),
                  "hostinger": ("node", "/data"), "contabo": ("node", "/home/node")}[platform]
    shown = computer.run("install-timer.sh", "--platform", platform, "--root", str(root),
                         "--identity-user", user, "--identity-home", home).stdout
    if platform == "mac":
        return int(re.search(r"<key>StartInterval</key>\s*<integer>(\d+)", shown).group(1))
    return {"*/2 * * * * ": 120, "* * * * * ": 60}[
        re.search(r"^ *(\S+ \* \* \* \* )HOME=", shown, re.M).group(1)]


def bridge_looks(computer, *swaps):
    """The order bridge's timer goes off. Nobody can be woken: there is no openclaw command."""
    here = computer.at / "run-timer.sh"
    here.write_text(swapped(
        computer.timers / "run-timer.sh",
        ("      /" + "Users/*) : ;;", '      "%s"/*) : ;;' % computer.home.parent),
        ('  mac)       PATH="/usr/local/bin:', '  mac)       PATH="%s:/usr/local/bin:' % (
            computer.at / "bin")), *swaps))
    return subprocess.run(["/bin/sh", str(here)], capture_output=True, text=True, timeout=120, env=dict(
        computer.guard, HOME=str(computer.home), DS_PLATFORM="mac", PATH="/usr/bin:/bin",
        DS_SKILL_ROOT=str(computer.skill), OPENCLAW_BIN=str(computer.at / "nobody")))


def kicked(computer):
    log = computer.at / "launchctl.log"
    return [x for x in log.read_text().splitlines() if x.startswith("kickstart")] if log.exists() else []


@pytest.mark.parametrize("computer", ["mac"], indirect=True)
def test_r_pop_3_an_order_from_the_phone_is_started_within_two_minutes(computer, kie, studio):
    assert bridge_every(computer, "mac", computer.home) == 120       # as today until it is on
    computer.switch_on()
    studio.pair(computer)
    every = bridge_every(computer, "mac", computer.home)
    began = time.monotonic()
    looked = bridge_looks(computer)
    # no session was there to be woken, and the bridge still says so the way it did before
    assert looked.returncode == 70 and "WAKE failed" in looked.stderr, looked.stderr
    assert kicked(computer) == ["kickstart gui/%d/%s" % (os.getuid(), LABEL)], looked.stderr
    engine = computer.fire()                       # what launchd does when it is told that
    assert wait_for(lambda: kie.sends), computer.log()
    # the longest wait: the order came in just after the bridge had looked
    assert every + time.monotonic() - began < 120
    assert engine.wait(120) == 0
    everything_once(computer.runs / "r_waiting01", kie)

    # and /drama-studio prints it: `/drama-studio start` runs this same command by hand
    typed = subprocess.run(
        [sys.executable, str(computer.skill / "shared-bridge" / "studio_bridge.py"), "poll",
         "--skill-root", str(computer.skill), "--runs", str(computer.runs)],
        capture_output=True, text=True, timeout=120, env=dict(
            computer.guard, HOME=str(computer.home), PATH=os.environ["PATH"]))
    assert json.loads(typed.stdout)["order_id"] == "r_waiting01", typed.stderr


@pytest.mark.parametrize("computer", ["mac"], indirect=True)
def test_r_pop_3_goes_red_when_the_bridge_does_not_wake_the_engine(computer, kie, studio):
    computer.switch_on()
    studio.pair(computer)
    bridge_looks(computer, ("keep-alive.sh\" --now", "keep-alive.sh\" >/dev/null 2>&1 --later"))
    assert kicked(computer) == []


def test_in_a_container_too_the_order_is_started_at_once(computer, kie):
    run = computer.order("landed", dict(ORDER, see=[]))
    assert computer.run("keep-alive.sh", "--now").returncode == 0    # not switched on: nothing
    time.sleep(1)
    assert len(lines(run)) == 1
    for platform, root in (("hostinger", computer.home), ("contabo", computer.runs.parent)):
        assert bridge_every(computer, platform, root) == 120
    computer.switch_on()
    for platform, root in (("hostinger", computer.home), ("contabo", computer.runs.parent)):
        assert bridge_every(computer, platform, root) == 60
    assert computer.run("keep-alive.sh", "--now").returncode == 0
    # wait for the finished-order line (ledger.next_line); the counted parts can all be done while the last uncounted item still runs
    assert wait_for(lambda: state(run)["next"] == "Everything is done. Your video is ready."), computer.log()
    everything_once(run, kie)


# ── R-ENG-1: the run keeps going with no chat session open ──────────────────

@both
def test_r_eng_1_to_the_first_approval_and_then_to_delivery_with_no_session(computer, kie):
    computer.switch_on()
    run = computer.order("no-session")
    computer.tick()
    waiting = "We are waiting for your answer: " + ASK
    assert state(run)["next"] == waiting
    assert kie.accepted("face-01") == 1            # the pictures did not wait for the answer
    told = lines(run)

    def turns():
        return len((computer.runs / "turns").read_text().splitlines())
    for _ in range(3):                             # nobody answers: nothing is filled in, nothing
        before = turns()                           # is sent again, and every tick gives the parts
        computer.tick()                            # a turn, which is what a reminder needs
        assert lines(run) == told and state(run)["next"] == waiting and turns() > before

    # once a day, on a day with an open run, Skill 74 looks for new models
    looked = computer.runs.parent / "looked"
    assert looked.read_text() == "x"
    os.utime(computer.runs / ".model-lists-looked-at", (0, 0))

    (run / "answer").write_text("Approve")
    computer.tick()
    everything_once(run, kie)
    assert looked.read_text() == "xx"
    assert json.loads((computer.runs / "open-runs.json").read_text()) == []
    assert computer.quiet() and computer.log() == ""


# ── one entry, only on a person's word, and it comes back after a rebuild ───

def container_registers(computer):
    """What install.sh and update-skills.sh run on every pass, in a container."""
    copy = script(computer.timers / "register-here.sh", swapped(
        computer.timers / "install-timer.sh",
        ('DEF_HOME="/data"; DEF_ROOT="/data"\n    HOME_RE=\'^/data$\'',
         'DEF_HOME="$SCRATCH"; DEF_ROOT="$SCRATCH"\n    HOME_RE=.'),
        ("    /tmp/*|/var/tmp/*|/private/tmp/*)", "    /no-such-folder/*)")))
    done = computer.run(copy.name, "--platform", "hostinger", "--register",
                        SCRATCH=str(computer.home))
    assert done.returncode == 0, done.stderr
    return done


def tags(computer):
    return [line.rsplit("# ", 1)[-1] for line in computer.crontab()]


def test_an_update_never_switches_it_on_and_puts_it_back_after_a_rebuild(computer):
    computer.user = "node"
    (computer.at / "crontab").write_text("15 3 * * * other-job # somebody else's\n")
    container_registers(computer)
    assert tags(computer) == ["somebody else's", "drama-studio-timer"]

    assert "drama-studio-engine" in computer.run("install-keep-alive.sh").stdout      # the plan
    assert tags(computer) == ["somebody else's", "drama-studio-timer"]
    assert not (computer.runs / ".keep-alive-on").exists()

    computer.switch_on()
    want = ["somebody else's", "drama-studio-timer", "drama-studio-engine"]
    assert tags(computer) == want
    before = computer.crontab()
    computer.switch_on()
    assert computer.crontab() == before            # a second time changes nothing

    (computer.at / "crontab").unlink()             # the container was rebuilt; its volume was not
    container_registers(computer)
    assert sorted(tags(computer)) == sorted(want[1:])
    container_registers(computer)
    assert sorted(tags(computer)) == sorted(want[1:])

    assert computer.run("uninstall.sh", "--apply").returncode == 0
    container_registers(computer)
    assert tags(computer) == ["drama-studio-timer"]                  # off stays off


def test_it_says_so_when_the_container_has_no_cron_to_run_it(computer):
    (computer.at / "crontab").write_text("15 3 * * * other-job\n")
    (computer.at / "crontab-broken").touch()
    unread = computer.run("install-keep-alive.sh", "--apply")
    assert unread.returncode == 2 and "was not touched" in unread.stderr
    assert computer.crontab() == ["15 3 * * * other-job"]
    (computer.at / "crontab-broken").unlink()
    (computer.at / "cron-is-off").touch()
    off = computer.run("install-keep-alive.sh", "--apply")
    assert off.returncode == 2 and "cron is not running" in off.stderr
    (computer.at / "crontab-broken").touch()       # and it is not called off while it is still on
    stuck = computer.run("uninstall.sh", "--apply")
    assert stuck.returncode == 3 and tags(computer)[-1] == "drama-studio-engine"
    assert (computer.runs / ".keep-alive-on").exists()


@pytest.mark.parametrize("computer", ["mac"], indirect=True)
def test_on_a_mac_it_is_one_launchd_entry(computer):
    def asked():
        return [x.split()[0] for x in (computer.at / "launchctl.log").read_text().splitlines()
                if not x.startswith("print")]
    computer.run("install-keep-alive.sh")
    assert not computer.agent.exists() and not (computer.at / "launchctl.log").exists()
    computer.switch_on()
    assert plistlib.loads(computer.agent.read_bytes())["Label"] == LABEL
    assert [p.name for p in computer.agent.parent.iterdir()] == [LABEL + ".plist"]
    computer.switch_on()
    assert asked() == ["bootstrap"]
    computer.agent.write_text(computer.agent.read_text().replace(">60<", ">900<"))
    computer.switch_on()                           # an older entry is replaced, and loaded again
    assert asked() == ["bootstrap", "bootout", "bootstrap"] and computer.entry()[2] == 60
    assert computer.run("uninstall.sh", "--apply").returncode == 0
    assert not computer.agent.exists() and not (computer.at / "loaded").exists()


def test_the_old_keep_alive_job_goes_once_no_order_needs_it(computer):
    old, book = computer.at / "old-job", computer.runs / ".keepalive" / "run-registry.json"
    stone = computer.home / ".openclaw" / "workspace" / ".cron-tombstones" / "skill75-keepalive"
    old.touch()
    assert "still on the old flow" in computer.switch_on() and old.exists()    # no engine order yet
    computer.order("new-order")
    book.parent.mkdir()
    (computer.runs / "old-order").mkdir()
    book.write_text(json.dumps({"runs": {"old-order": {"state": "active"}}}))
    assert "still on the old flow" in computer.switch_on()
    assert old.exists() and not stone.exists()
    book.write_text(json.dumps({"runs": {"old-order": {"state": "complete"}}}))
    computer.switch_on()
    assert not old.exists() and stone.exists()     # and its installer respects the stone
    assert tags(computer) == ["drama-studio-engine"]                 # --old-only left the new one


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q"]))
