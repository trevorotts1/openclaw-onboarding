#!/usr/bin/env python3
"""U03: one KIE pace number and one shared counter.

R-KIE-1  the window length is written in one place; a planted second copy is found. No old 15 s pace
         sentence stays in Skill 75 or shared-utils; a planted old copy in any corrected file is found.
R-KIE-2  three programs, 40 fake jobs each, one key: never more than 20 in 10 s, out in 60 s, fair turns.
R-REG-3  two programs, 100 fake jobs at the same moment, one key: never more than 20 in 10 s, out in 50 s.

The senders are real separate programs on the real clock (about 55 s). KIE is fake: a send is one line in a file.

Run: python3 -m pytest 75-drama-song-ad-factory/scripts/ds_tests/test_ds_u03.py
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
import errno
import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import pytest

S75 = Path(__file__).resolve().parents[2]
SKILLS = S75.parent
SHARED = SKILLS / "shared-utils"
# Neighbours stand numbered in onboarding (66-kie-image, ...) and plain in a claude-nine install (kie-image, ...).
def _neighbour(*names):
    return next((SKILLS / n for n in names if (SKILLS / n).is_dir()), SKILLS / names[0])


S74 = _neighbour("74-kie-live-adapter", "kie-live-adapter")
KIE_SKILLS = tuple(p.name for p in (_neighbour("66-kie-image", "kie-image"), _neighbour("67-kie-video", "kie-video"),
                                    _neighbour("68-kie-audio", "kie-audio"), S74))
PACE_FILE = "%s/references/speed-limits.json" % S75.name
KEY = "fake-key-for-u03"
JOBS, SECONDS = 20, 10.0          # KIE's own limit, https://docs.kie.ai/

# Skill 74's real submit on its own fake transport; every POST to KIE is written down by left().
SKILL74 = """
import os, sys
sys.path.insert(0, os.path.join(sys.argv[1], "tests"))
from fakes import K, MODEL, FakeTransport, std_routes
class Fake(FakeTransport):
    def request(self, method, url, *a, **k):
        if method == "POST":
            left()
        return super().request(method, url, *a, **k)
env = dict(os.environ, KIE_LIVE_ADAPTER_MODE="active", KIE_PROMPT_POLICY_TEST_OFF="1", KIE_LIVE_MIN_SPACING="0",
           KIE_LIVE_CACHE_DIR=os.path.join(os.environ["HOME"], "cache74"))
adapter = K.Adapter(env=env, transport=Fake(std_routes()))
def submit(dry_run=False):
    return adapter.cmd_submit({"model": MODEL, "input": {"prompt": "a boat", "resolution": "1K"}}, dry_run)
"""

SENDER = """
import sys, time
who, jobs, log, core, shared = sys.argv[2], int(sys.argv[3]), sys.argv[4], sys.argv[5], sys.argv[6]
def left():
    with open(log, "a") as f:
        f.write("%s %r\\n" % (who, time.time()))
if who == "drama-studio":
    sys.path.insert(0, core)
    import load_governor
    def send():
        load_governor.kie_request(left, "job", generation=True)
elif who == "presentation":
    sys.path.insert(0, shared)
    import kie_counter
    def send():
        kie_counter.kie_acquire()
        left()
else:
""" + "".join("    %s\n" % line for line in SKILL74.splitlines()) + """
    submit(dry_run=True)
    def send():
        r = submit()
        assert r["state"] == "queued", r
print("ready", flush=True)
sys.stdin.readline()
for _ in range(jobs):
    send()
"""


def env_for(box, **more):
    (box / "home").mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, HOME=str(box / "home"), KIE_API_KEY=KEY, PYTHONDONTWRITEBYTECODE="1", **more)
    env.pop("OPENCLAW_SKILLS_DIR", None)
    env.pop("DSAF_GOVERNOR_DIR", None)
    return env


def python(code, *argv, box):
    p = subprocess.run([sys.executable, "-c", code] + [str(a) for a in argv], env=env_for(box), cwd=str(box),
                       capture_output=True, text=True, timeout=120)
    assert p.returncode == 0, p.stdout + p.stderr
    return p.stdout


def rows(box):
    f = box / "home" / ".cache" / "drama-song-ad-factory" / "kie-rate" / hashlib.sha256(
        KEY.encode()).hexdigest()[:12] / "stamps.json"
    return json.loads(f.read_text())


# ── the two sending tests ────────────────────────────────────────────────────
@pytest.fixture(scope="module")
def sends(tmp_path_factory):
    """{test: [(program, second it left)]}; both groups run at the same time, each on its own counter file."""
    groups = {"R-REG-3": {"drama-studio": 50, "presentation": 50},
              "R-KIE-2": {"drama-studio": 40, "presentation": 40, "kie-skill": 40}}
    box = {g: tmp_path_factory.mktemp(g) for g in groups}
    programs = [subprocess.Popen(
        [sys.executable, "-c", SENDER, str(S74), who, str(n), str(box[g] / "log"), str(S75 / "scripts" / "core"),
         str(SHARED)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, cwd=str(box[g]), env=env_for(box[g]))
        for g, group in groups.items() for who, n in group.items()]
    try:
        for p in programs:
            assert p.stdout.readline().strip() == "ready"
        for p in programs:                              # all of them start at the same moment
            p.stdin.write("\n")
            p.stdin.flush()
        for p in programs:
            assert p.wait(timeout=180) == 0
    finally:
        for p in programs:
            if p.poll() is None:
                p.kill()
            p.stdin.close()
            p.stdout.close()
            p.wait()
    out = {}
    for g in groups:
        lines = [x.split() for x in (box[g] / "log").read_text().splitlines()]
        out[g] = sorted(((who, float(t)) for who, t in lines), key=lambda x: x[1])
    return out


def problems(sent, jobs, limit_s, fair=0):
    """What is wrong with a list of sends; [] when it keeps the rule."""
    times, bad = sorted(t for _, t in sent), []
    if len(times) != jobs:
        bad.append("%d jobs left, not %d" % (len(times), jobs))
    worst = max(sum(t <= u < t + SECONDS for u in times) for t in times)
    if worst > JOBS:
        bad.append("%d jobs in one window" % worst)
    if times[-1] - times[0] > limit_s:
        bad.append("took %.1f s" % (times[-1] - times[0]))
    for k in range(jobs // JOBS if fair else 0):
        start = times[0] + k * SECONDS
        for who in {w for w, _ in sent}:
            n = sum(w == who and start <= t < start + SECONDS for w, t in sent)
            left = sum(w == who and t >= start for w, t in sent)
            if n < min(fair, left):      # fewer than `fair` left and all of them out: it finished, it was not starved
                bad.append("%s got %d jobs out in window %d" % (who, n, k + 1))
    return bad


def test_r_reg_3_two_senders_100_jobs_in_50_seconds(sends):
    assert problems(sends["R-REG-3"], 100, 50) == []


def test_r_kie_2_three_programs_120_jobs_fair_turns(sends):
    assert problems(sends["R-KIE-2"], 120, 60, fair=4) == []


def test_the_sending_checks_can_fail(sends):
    good = sends["R-KIE-2"]
    first = good[0][1]
    assert "21 jobs in one window" in problems(good + [("uncounted", first)], 121, 60)
    assert any("took" in x for x in problems(good[:-1] + [("drama-studio", first + 61)], 120, 60))
    greedy = [("drama-studio" if t < first + SECONDS else who, t) for who, t in good]
    assert "presentation got 0 jobs out in window 1" in problems(greedy, 120, 60, fair=4)


@pytest.mark.parametrize("out,wrong", [      # jobs out in windows 1 to 6; every program has 40, every window holds 20
    # as on GitHub, 24 December 2026: 38 of its 40 were out after five windows, so only 2 were left for the last one
    ({"drama-studio": [6, 6, 6, 7, 7, 8], "presentation": [8, 8, 8, 7, 7, 2], "kie-skill": [6, 6, 6, 6, 6, 10]}, []),
    # 24 jobs still waiting when window 3 opened, 3 out
    ({"drama-studio": [6, 6, 9, 6, 6, 7], "presentation": [8, 8, 3, 8, 8, 5], "kie-skill": [6, 6, 8, 6, 6, 8]},
     ["presentation got 3 jobs out in window 3"]),
    # 2 jobs still waiting when window 5 opened, 1 out: nearly finished is not finished
    ({"drama-studio": [5, 5, 6, 5, 10, 9], "presentation": [10, 10, 9, 9, 1, 1], "kie-skill": [5, 5, 5, 6, 9, 10]},
     ["presentation got 1 jobs out in window 5"]),
])
def test_r_kie_2_fair_turns_are_for_a_program_that_still_has_jobs_waiting(out, wrong):
    sent = [(who, k * 10.25 + i / 100) for who, windows in out.items() for k, n in enumerate(windows) for i in range(n)]
    assert problems(sent, 120, 60, fair=4) == wrong


# ── R-KIE-1: one number ──────────────────────────────────────────────────────
# Copies that were on main before U03 and sit outside U03's paths. Each one goes when its owner moves that sender to
# the shared counter; then its line here goes too. A copy that is not on this list fails the test.
STILL_THERE = {
    "shared-utils/signature_launch/limiters.py",                                              # Signature Launch
    "46-kie-callback-relay/kie-slide-submitter.js",                                           # Skill 46
    "71-blackceo-signature-page/scripts/swarm_runner.py",                                     # Skill 71
    "23-ai-workforce-blueprint/templates/presentation-render/kie_generate.py",                # Skill 51's unit U4
    "23-ai-workforce-blueprint/templates/presentation-render/render_deck.py",
    "23-ai-workforce-blueprint/templates/role-library/presentations/scripts/kie_generate.py",
    "23-ai-workforce-blueprint/templates/role-library/presentations/scripts/kie_tasks.py",
    "23-ai-workforce-blueprint/templates/role-library/presentations/scripts/workbook_builder.py",
    "23-ai-workforce-blueprint/templates/role-library/presentations/scripts/presentation_job/governor.py",
}
_WINDOW = re.compile(r"""(?ix) (?<![\w.]) ["']? (?P<name> \w*window\w* ) ["']? (?: \s*:\s* (?:float|int) )?
    \s*[:=]\s* (?: \d+ \s*,\s* )? (?: 10 | 15 | 1[05]_?000 ) (?: \.0+ )? \b (?! \s*[*/\d] )""")
_PER_WINDOW = re.compile(r"""(?i)\w*requests?_per_1[05]_?s\w*["']?\s*[:=]\s*\d""")
_RATE_WORD = re.compile(r"(?i)kie|rate|cap|submit|request|limit|pace|bucket|create")


def window_copies(root):
    """Every program or data file in a skill folder that writes the KIE window length down (10 or the old 15 seconds)."""
    found = set()
    scanned = {S75.name, "shared-utils", *KIE_SKILLS} | {re.sub(r"^\d\d-", "", p.split("/")[0]) for p in STILL_THERE}
    for top in sorted(p for p in root.iterdir() if p.is_dir() and (re.match(r"\d\d-", p.name) or p.name in scanned)):
        for base, dirs, files in os.walk(top):
            # department-groups is a second copy of the role library; tests write the number down to check it
            dirs[:] = [d for d in dirs if d not in ("node_modules", "__pycache__", "tests", "ds_tests", "department-groups")]
            for name in files:
                if name.startswith("test_") or not name.endswith((".py", ".json", ".js", ".mjs", ".cjs", ".ts", ".sh")):
                    continue
                path = Path(base) / name
                text = path.read_text(encoding="utf-8", errors="replace")
                low = text.lower()
                kie = "kie" in low and "window" in low
                if not kie and "per_1" not in low:
                    continue
                paced = any(w in low for w in ("createtask", "requests_per_window", "rolling"))
                for line in text.splitlines():
                    code = line.split("#")[0].split("//")[0]
                    if _PER_WINDOW.search(code) or kie and any(
                            _RATE_WORD.search(m["name"]) or
                            paced and m["name"].lower() in ("window", "window_s", "window_ms", "window_seconds")
                            for m in _WINDOW.finditer(code)):
                        found.add(path.relative_to(root).as_posix())
    return found


def test_r_kie_1_the_window_is_written_in_one_place():
    found = window_copies(SKILLS)
    left = sorted(found & STILL_THERE)
    print("copies outside U03's paths, still on main: %s" % left)
    plain = lambda p: re.sub(r"^\d\d-", "", p, count=1)      # folder numbering differs between layouts; files are the same
    assert {plain(p) for p in found} - {plain(p) for p in STILL_THERE} == {plain(PACE_FILE)}
    assert not [p for p in left if p.startswith(KIE_SKILLS)]


@pytest.mark.parametrize("where,line", [      # the four copies U03 removed, as they stood on main, and one new one
    (f"{S75.name}/scripts/core/load_governor/load_governor.py", "KIE_MAX, KIE_WINDOW_S = 20, 15.0  # KIE"),
    (f"{S75.name}/references/time-budgets.json", '{"sending_pace_requests_per_15s": 20}'),
    (f"{S75.name}/scripts/core/lane_planner.py", "KIE_WINDOW_S = 10.0"),
    (f"{S75.name}/scripts/core/speed/speed.py", '"pacing": {"requests_per_window": 20, "window_seconds": 15.0},'),
    (f"{KIE_SKILLS[0]}/scripts/new_sender.py", 'KIE = {"rate_window_ms": 10000}'),
])
def test_r_kie_1_a_planted_second_copy_is_found(tmp_path, where, line):
    today = (SKILLS / where).read_text(encoding="utf-8") if (SKILLS / where).is_file() else ""
    for rel, text in ((PACE_FILE, (SKILLS / PACE_FILE).read_text()), (where, today + "\n" + line)):
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(text, encoding="utf-8")
    assert window_copies(tmp_path) == {PACE_FILE, where}


_OLD_PACE = re.compile(r"""(?ix) \b(?:20|twenty)\b [^.]{0,60}? \b(?:per|every|each|in|/)\b [^.]{0,25}?
    \b(?:15|fifteen) [\s-]? (?:s\b|secs?\b|seconds?\b)""")
_OLD_WINDOW = re.compile(r"""(?ix) \b(?:15|fifteen) [\s-]? (?:s\b|secs?\b|seconds?\b) \b [^.]{0,25}?
    \b(?:window|bucket)\b""")


def old_pace_statements(root):
    """Files in Skill 75 and shared-utils, prose included, that still state the old 15 s KIE pace."""
    found = set()
    for top in (S75.name, "shared-utils"):
        for base, dirs, files in os.walk(root / top):
            dirs[:] = [d for d in dirs if d not in ("node_modules", "__pycache__", "tests", "ds_tests", "department-groups")]
            for name in files:
                if name.startswith("test_") or name == "CHANGELOG.md" or not name.endswith(
                        (".py", ".json", ".js", ".mjs", ".cjs", ".ts", ".sh", ".md", ".txt", ".yaml", ".yml")):
                    continue
                path = Path(base) / name
                flat = " ".join(path.read_text(encoding="utf-8", errors="replace").split())
                if _OLD_PACE.search(flat) or _OLD_WINDOW.search(flat):
                    found.add(path.relative_to(root).as_posix())
    return found


def test_r_kie_1_no_old_pace_stays_in_skill_75_or_shared_utils():
    left = sorted(old_pace_statements(SKILLS))
    print("old pace statements left: %s" % left)
    assert left == []


@pytest.mark.parametrize("where,line", [      # the old pace each corrected file carried on main
    (f"{S75.name}/SKILL.md", "at most 20 NEW generation requests per rolling 15 s in total"),
    (f"{S75.name}/references/stage-runbook.md", "at most 20 new generation requests per 15 s in total"),
    (f"{S75.name}/scripts/core/never_again.py",
     '"whole batch in one burst paced at 20 requests "\n"per 15 s (N-79)"'),
    (f"{S75.name}/scripts/core/kie_dispatch/dispatch_gates.py",
     '"%d ready jobs belong in one burst paced at 20 per 15 s; "'),
    (f"{S75.name}/scripts/core/kie_dispatch/kie_dispatch.py",
     "paced at 20 per 15 s by the governor (N-79)."),
])
def test_r_kie_1_a_planted_old_pace_in_a_corrected_file_is_found(tmp_path, where, line):
    target = tmp_path / where
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(line + "\n", encoding="utf-8")
    assert old_pace_statements(tmp_path) == {where}


def test_r_kie_1_burst_receipt_reads_the_one_pace_not_a_typed_in_20(tmp_path):
    """Without speed.pacer the burst receipt takes the pace from the one reader, never a typed-in number."""
    code = ("import sys, types; sys.path.insert(0, sys.argv[1])\n"
            "sys.modules['speed'] = types.ModuleType('speed')      # speed.pacer cannot be imported\n"
            "import kie_dispatch.kie_dispatch as KD\n"
            "KD._LG.kie_pace = lambda: (7, 2.0)\n"
            "print(KD.submit_burst([])['paced_per_window'])")
    assert python(code, S75 / "scripts/core", box=tmp_path).strip() == "7"


def lone_tree(root, *parts):
    """A skills folder that holds only these files or folders of the real one."""
    for part in parts:
        src, dst = SKILLS / part, root / part
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(src, dst) if src.is_dir() else shutil.copy(src, dst)
    return root


def test_r_kie_1_every_reader_follows_the_one_number(tmp_path):
    read = ("import sys; sys.path[:0] = sys.argv[1:]\nimport kie_counter, lane_planner, load_governor\nfrom speed import speed\n"
            "print(kie_counter.pace(), load_governor.load_governor.kie_pace(), speed.pacing(), lane_planner.lane_share(1), "
            "lane_planner.lane_share(3))")
    assert python(read, SHARED, S75 / "scripts/core", box=tmp_path).strip() == "(20, 10.0) (20, 10.0) (20, 10.0) 20 6"
    root = lone_tree(tmp_path / "skills", "shared-utils/kie_counter.py", PACE_FILE, f"{S75.name}/scripts/core")
    pace = json.loads((root / PACE_FILE).read_text())
    pace["pacing"] = {"requests_per_window": 40, "window_seconds": 7}
    (root / PACE_FILE).write_text(json.dumps(pace))
    assert python(read, root / "shared-utils", root / S75.name / "scripts/core",
                  box=tmp_path).strip() == "(40, 7.0) (40, 7.0) (40, 7.0) 40 12"


# ── R-KIE-2: one counter ─────────────────────────────────────────────────────
def test_r_kie_2_the_counter_file_did_not_move_and_never_holds_the_key(tmp_path):
    python("import sys; sys.path.insert(0, sys.argv[1])\nimport load_governor; load_governor.kie_acquire()",
           S75 / "scripts/core", box=tmp_path)
    assert len(rows(tmp_path)) == 1                      # rows() reads the path the rule names
    for f in (tmp_path / "home").rglob("*"):
        assert KEY not in str(f) and not (f.is_file() and KEY in f.read_text())


def test_r_kie_2_one_job_is_one_slot(tmp_path):
    """Skill 75 asks twice around one song and then starts Skill 74, which asks again: that is still one job."""
    child = "def left(): pass\n" + SKILL74 + "r = submit()\nassert r['state'] == 'queued', r\n"
    parent = ("import subprocess, sys; sys.path.insert(0, sys.argv[1])\nimport load_governor as G\n"
              "def skill74(): subprocess.run([sys.executable, '-c', sys.argv[3], sys.argv[2]], check=True)\n"
              "G.kie_request(lambda: G.kie_request(skill74, generation=True), generation=True)\n")
    python(parent, S75 / "scripts/core", S74, child, box=tmp_path)
    after_one = rows(tmp_path)
    assert len(after_one) == 1 and isinstance(after_one[0], float)
    python(child, S74, box=tmp_path)                     # Skill 74 on its own counts its own job
    assert len(rows(tmp_path)) == 2


def test_r_kie_2_a_dead_programs_ticket_is_dropped_after_60_seconds(tmp_path):
    code = ("import json, sys; sys.path.insert(0, sys.argv[1])\nimport kie_counter as C\nt = [1000.0]\n"
            "f = C.counter_file(); f.parent.mkdir(parents=True)\n"
            "f.write_text(json.dumps([{'program': 0, 'asked': 990.0, 'seen': 1000.0}]))\n"
            "print(C.kie_acquire(sleep=lambda s: t.__setitem__(0, t[0] + s), clock=lambda: t[0]))")
    assert 1060.0 <= float(python(code, SHARED, box=tmp_path)) < 1061.0


def test_r_kie_2_without_fcntl_two_takers_never_hold_the_lock_together(tmp_path, monkeypatch):
    """Windows has no fcntl. This msvcrt gives up at once when the file is taken, so a taker has to keep trying."""
    held, refused, guard = [], [], threading.Lock()

    def locking(fd, mode, nbytes):
        with guard:
            if mode == msvcrt.LK_UNLCK:
                held.remove(fd)
            elif held:
                refused.append(fd)
                raise OSError(errno.EACCES if mode == msvcrt.LK_NBLCK else errno.EDEADLK, "the file is locked")
            else:
                held.append(fd)
    msvcrt = SimpleNamespace(LK_UNLCK=0, LK_LOCK=1, LK_NBLCK=2, locking=locking)      # the real module's numbers
    monkeypatch.setitem(sys.modules, "fcntl", None)      # import fcntl now fails, as it does on Windows
    monkeypatch.setitem(sys.modules, "msvcrt", msvcrt)
    spec = importlib.util.spec_from_file_location("kie_counter_windows", SHARED / "kie_counter.py")
    counter = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(counter)

    path, inside, most, deadline = tmp_path / "stamps.json", [], [], time.monotonic() + 5

    def take(who):
        for _ in range(20):
            with counter._locked(path) as rows:
                inside.append(who)
                while not refused and time.monotonic() < deadline:      # hold it until the other one was turned away
                    time.sleep(0.001)
                time.sleep(0.001)
                most.append(len(inside))
                rows.append(who)
                inside.remove(who)
    with ThreadPoolExecutor(2) as pool:
        for taker in [pool.submit(take, who) for who in ("first", "second")]:
            taker.result(timeout=60)
    assert refused and max(most) == 1 and not held
    assert sorted(json.loads(path.read_text())) == ["first"] * 20 + ["second"] * 20      # no write was lost


def uncounted_sends(folder):
    """Lines in a skill's scripts that reach KIE to start a job without the counter."""
    hits = []
    for path in sorted(p for p in folder.rglob("*") if p.suffix in (".py", ".sh")):
        adapter = path.name == "kie_live_adapter.py"
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            client = re.search(r"urlopen|build_opener|http\.client|\brequests\.(post|request)|\bcurl\s+-", line)
            start = re.search(r"""\.(call|request)\(\s*["']POST["']\s*,\s*self\.api\s*\+\s*path""", line)
            if (client and not adapter) or (start and "job=True" not in line):
                hits.append("%s:%d" % (path.name, n))
    return hits


def test_r_kie_2_every_job_start_in_the_four_kie_skills_is_counted(tmp_path):
    assert {s: uncounted_sends(SKILLS / s / "scripts") for s in KIE_SKILLS} == {s: [] for s in KIE_SKILLS}
    source = (S74 / "scripts/kie_live_adapter.py").read_text(encoding="utf-8")
    assert source.count("job=True") == 2                 # createTask and the synchronous endpoints
    (tmp_path / "kie_live_adapter.py").write_text(source.replace(", job=True", ""))
    (tmp_path / "own_client.py").write_text("urllib.request.urlopen(CREATE_URL, body)\n")
    assert len(uncounted_sends(tmp_path)) == 3


def test_no_counter_or_no_pace_file_is_a_plain_refusal_and_nothing_is_sent(tmp_path):
    alone = lone_tree(tmp_path / "skills", S74.name, f"{S75.name}/scripts/core/load_governor",
                      f"{S75.name}/scripts/core/speed")
    submit = "n = []\ndef left(): n.append(1)\n" + SKILL74 + "r = submit()\nprint(r['state'], r['error']['code'], len(n))"
    govern = ("import sys; sys.path.insert(0, sys.argv[1])\nimport load_governor as G\nn = []\n"
              "try:\n    G.kie_request(lambda: n.append(1), generation=True)\n"
              "except G.KieRateLimitError as e:\n    print(e.code, 'No KIE job was sent' in str(e), len(n))")
    burst = ("import sys; sys.path.insert(0, sys.argv[1])\nfrom speed import burst\nn = []\n"
             "try:\n    burst.run_burst(n.append, [{}], picture_gate_passed=True)\n"
             "except Exception as e:\n    print(e.code, 'No KIE job was sent' in str(e), len(n))")
    core = alone / S75.name / "scripts/core"
    assert python(submit, alone / S74.name, box=tmp_path).split() == ["fail", "kie_counter_missing", "0"]
    assert python(govern, core, box=tmp_path).split() == ["KIE_COUNTER_MISSING", "True", "0"]
    assert python(burst, core, box=tmp_path).split() == ["KIE_COUNTER_MISSING", "True", "0"]
    lone_tree(alone, "shared-utils/kie_counter.py")      # the counter is back, the pace file is not
    assert python(submit, alone / S74.name, box=tmp_path).split() == ["fail", "kie_counter_unusable", "0"]
    assert python(govern, core, box=tmp_path).split() == ["KIE_COUNTER_UNUSABLE", "True", "0"]
    assert python(burst, core, box=tmp_path).split() == ["KIE_PACE_UNREADABLE", "True", "0"]


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q"]))
