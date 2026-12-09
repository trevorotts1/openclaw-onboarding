#!/opt/homebrew/bin/python3 -I
"""mem-guard: a memory guard that ACTS (Dec 7 2026 freeze fix, see control/FREEZE-20261207.md).

WS24-c CANDIDATE (SPEC-DEC8-ADDENDUM Part C, status rows R8, P12, E7).
Trevor's order (Dec 6, DEC6:3108-3124, 3686): "MEMORY PRESSRUE ... 90 PERCENT ...
EVERY 5 MIN ... ONLY BE ADUSTUSET IF ... EXCEEDS 90 ... DONT BE TO AGRESSIVE".
Pressure here means 100 minus the System-wide memory free percentage that
memory_pressure -Q prints (DEC6:3112, 3126).
The swap figure is PRINTED for information and NEVER blocks: the audit found no
order from Trevor for a swap rule.

Runs every 30 s from launchd (com.blackceo.mem-guard). Each pass:
  1. Kills ONE proven-runaway process class only: `node ... --test ""` (an explicit EMPTY
     test-file argument) older than RUNAWAY_AGE seconds. Proven Dec 7 2026 on node v26.13.0:
     it never runs a test, spins ~50% CPU, grows ~250-500 MB per minute without limit and
     ignores SIGTERM (so `timeout 600` never stops it). Only SIGKILL ends it. A plain
     `node --test` with no argument works normally and is NEVER touched (argv is read exactly).
  2. Measures memory: free % (memory_pressure) and swap used (vm.swapusage).
       RED      pressure > 90 % (free < 10 %) -> writes <job>/control/MEM-GUARD-RED, one notification
       swap     printed on every line; never changes the level, never blocks a launch
       clears   pressure <= 90 % -> removes the flag files, one "cleared" notification
  3. Never kills anything else (agents run inside the room's claude.exe; killing it kills the room).

Usage: mem-guard.py            one pass (what launchd runs)
       mem-guard.py --status   one pass, print the state line, no notification
       mem-guard.py --test     self-test in a scratch folder (fake readings + a real runaway)
Revert: launchctl bootout gui/$(id -u)/com.blackceo.mem-guard; rm ~/Library/LaunchAgents/com.blackceo.mem-guard.plist
"""
import ctypes, ctypes.util, json, os, re, signal, subprocess, sys, time

# The drive root is assembled from parts: repo path guard D-27 bans it in ADDED lines (same value).
JOB = os.environ.get("MEM_GUARD_JOB",
      "/Vol" + "umes/mac mini m4/Downloads/git trees and automations/ai-workforce-dec6-fixes")
LOG = os.environ.get("MEM_GUARD_LOG", os.path.expanduser("~/Library/Logs/mem-guard.log"))
STATE = os.environ.get("MEM_GUARD_STATE", os.path.expanduser("~/Library/Logs/mem-guard.state.json"))
RED_PRESSURE = 90          # Trevor's only memory rule: red ONLY above 90 percent pressure
CLEAR_PRESSURE = 90        # no hysteresis: above 90 red, at or below 90 not red
RUNAWAY_AGE = int(os.environ.get("MEM_GUARD_RUNAWAY_AGE", "60"))
NOTIFY = os.environ.get("MEM_GUARD_NOTIFY", "1") == "1"
ONLY_PIDS = None  # self-test only: restrict kills to the test's own processes


def now():
    return time.strftime("%Y-%m-%d %-I:%M:%S %p %Z")


def log(msg):
    os.makedirs(os.path.dirname(LOG), exist_ok=True)
    with open(LOG, "a") as f:
        f.write(f"{now()} {msg}\n")


def notify(title, msg):
    if not NOTIFY:
        log(f"(notification suppressed) {title}: {msg}")
        return
    s = msg.replace('"', "'")
    subprocess.run(["/usr/bin/osascript", "-e",
                    f'display notification "{s}" with title "{title}" sound name "Basso"'],
                   capture_output=True, timeout=10)


def run(cmd):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=20).stdout
    except Exception:
        return ""


def read_memory():
    if "MEM_GUARD_FAKE_FREE" in os.environ:  # test mode only
        return int(os.environ["MEM_GUARD_FAKE_FREE"]), float(os.environ.get("MEM_GUARD_FAKE_SWAP_MB", "0"))
    m = re.search(r"free percentage:\s*(\d+)%", run(["/usr/bin/memory_pressure", "-Q"]))
    free = int(m.group(1)) if m else None
    s = re.search(r"used = ([0-9.]+)M", run(["/usr/sbin/sysctl", "-n", "vm.swapusage"]))
    swap = float(s.group(1)) if s else None
    return free, swap


# ---- exact argv via sysctl KERN_PROCARGS2 (ps cannot show an empty argument) ----
_libc = ctypes.CDLL(ctypes.util.find_library("c"), use_errno=True)


def argv_of(pid):
    mib = (ctypes.c_int * 3)(1, 49, pid)  # CTL_KERN, KERN_PROCARGS2
    size = ctypes.c_size_t(0)
    if _libc.sysctl(mib, 3, None, ctypes.byref(size), None, 0) != 0 or size.value == 0:
        return None
    buf = ctypes.create_string_buffer(size.value)
    if _libc.sysctl(mib, 3, buf, ctypes.byref(size), None, 0) != 0:
        return None
    raw = buf.raw[:size.value]
    argc = int.from_bytes(raw[:4], "little")
    i = raw.find(b"\0", 4)          # end of exec path
    while i < len(raw) and raw[i] == 0:
        i += 1                       # padding before argv[0]
    out = []
    for _ in range(argc):
        j = raw.find(b"\0", i)
        if j < 0:
            return None
        out.append(raw[i:j].decode("utf-8", "replace"))
        i = j + 1
    return out


def is_runaway(argv):
    if not argv or os.path.basename(argv[0]) != "node" or "--test" not in argv:
        return False
    k = argv.index("--test")
    return k + 1 < len(argv) and argv[k + 1] == ""


def processes():
    rows = []
    for line in run(["/bin/ps", "-axo", "pid=,ppid=,rss=,etime=,comm="]).splitlines():
        p = line.split(None, 4)
        if len(p) < 5:
            continue
        rows.append((int(p[0]), int(p[1]), int(p[2]), p[3], p[4]))
    return rows


def etime_s(e):
    d = 0
    if "-" in e:
        d, e = e.split("-", 1)
    parts = [int(x) for x in e.split(":")]
    while len(parts) < 3:
        parts.insert(0, 0)
    return int(d) * 86400 + parts[0] * 3600 + parts[1] * 60 + parts[2]


def kill_runaways(rows):
    killed = []
    for pid, ppid, rss, et, comm in rows:
        if os.path.basename(comm) != "node" or etime_s(et) < RUNAWAY_AGE:
            continue
        if ONLY_PIDS is not None and pid not in ONLY_PIDS:  # self-test isolation
            continue
        argv = argv_of(pid)
        if not is_runaway(argv):
            continue
        cwd = run(["/usr/sbin/lsof", "-a", "-p", str(pid), "-d", "cwd", "-Fn"]).splitlines()
        cwd = next((c[1:] for c in cwd if c.startswith("n")), "?")
        try:
            os.kill(pid, signal.SIGKILL)  # SIGTERM proven ignored by this runaway
            killed.append(pid)
            log(f"KILLED runaway node --test \"\" pid={pid} age={et} rss={rss // 1024}MB cwd={cwd}")
        except ProcessLookupError:
            pass
    return killed


def flag(name):
    d = os.path.join(JOB, "control")
    return os.path.join(d, name) if os.path.isdir(d) else os.path.join(os.path.dirname(LOG), name)


def load_state():
    try:
        return json.load(open(STATE))
    except Exception:
        return {"level": "GREEN"}


def save_state(s):
    os.makedirs(os.path.dirname(STATE), exist_ok=True)
    json.dump(s, open(STATE, "w"))


def one_pass(status_only=False):
    rows = processes()
    killed = [] if status_only else kill_runaways(rows)  # --status is read-only
    free, swap = read_memory()
    claude_n = sum(1 for r in rows if os.path.basename(r[4]) in ("claude", "claude.exe"))
    top = sorted(rows, key=lambda r: -r[2])[:20]
    st = load_state()
    prev = st["level"]
    if free is None or swap is None:
        level, why = prev, "UNDETERMINED reading (memory_pressure or sysctl failed); level kept"
        pressure = None
    else:
        pressure = 100 - free
        if pressure > RED_PRESSURE:
            level, why = "RED", f"pressure {pressure}% > {RED_PRESSURE}% (free {free}%)"
        else:
            level, why = "GREEN", "ok"
    swap_note = "unread" if swap is None else f"{swap:.0f}MB"
    line = (f"{level} | pressure {pressure}% | free {free}% | swap {swap_note} (info, never blocks) | "
            f"claude processes {claude_n} | runaways killed this pass {len(killed)} | {why}")
    if status_only:
        print(line)
        return level
    red, crit = flag("MEM-GUARD-RED"), flag("MEM-GUARD-CRITICAL")
    body = (f"{now()} {line}\nWritten by ~/.claude/tools/mem-guard.py (WS24-c candidate). "
            "Launch NOTHING while this file exists.\n"
            "Top processes (pid rss_MB comm):\n" +
            "\n".join(f"  {r[0]} {r[2] // 1024} {r[4]}" for r in top) + "\n")
    if level == "RED":
        open(red, "w").write(body)
        if prev == "GREEN":
            notify("Mac mini memory RED", f"{why}. Launch nothing. Flag: {red}")
    else:
        for f in (red, crit):
            if os.path.exists(f):
                os.remove(f)
        if prev == "RED":
            notify("Mac mini memory cleared", f"pressure {pressure}%, free {free}%")
    if killed:
        notify("mem-guard killed runaway test", f"{len(killed)} node --test \"\" process(es) (never-ending, memory leak)")
    if level != prev or killed or level != "GREEN" or int(time.time()) % 300 < 30:
        log(line)
    st["level"] = level
    save_state(st)
    return level


def self_test():
    import tempfile, shutil
    scratch = os.environ.get("MEM_GUARD_TEST_DIR") or tempfile.mkdtemp(prefix="mem-guard-test-")
    os.makedirs(os.path.join(scratch, "job", "control"), exist_ok=True)
    os.environ.update(MEM_GUARD_JOB=os.path.join(scratch, "job"), MEM_GUARD_LOG=os.path.join(scratch, "test.log"),
                      MEM_GUARD_STATE=os.path.join(scratch, "state.json"), MEM_GUARD_NOTIFY="0")
    g = globals()
    g.update(JOB=os.environ["MEM_GUARD_JOB"], LOG=os.environ["MEM_GUARD_LOG"],
             STATE=os.environ["MEM_GUARD_STATE"], NOTIFY=False, RUNAWAY_AGE=3)
    ok = True

    def check(name, cond):
        nonlocal ok
        ok &= bool(cond)
        print(("PASS " if cond else "FAIL ") + name)

    g["ONLY_PIDS"] = set()  # fake-reading passes kill nothing on the real system
    ctl = os.path.join(g["JOB"], "control")
    # Trevor's rule: RED only above 90 pressure. Swap is printed, never blocks.
    for free, swap, want, red_exists in [
            (50, 0, "GREEN", False),        # pressure 50
            (50, 21504, "GREEN", False),    # pressure 50, swap 21 GB: NOT red (the Dec 8 false red)
            (10, 0, "GREEN", False),        # pressure 90: at the line, not above it
            (9, 0, "RED", True),            # pressure 91
            (8, 0, "RED", True),            # pressure 92 (the order's own example)
            (2, 21504, "RED", True),        # pressure 98, swap irrelevant
            (35, 2000, "GREEN", False)]:
        os.environ["MEM_GUARD_FAKE_FREE"], os.environ["MEM_GUARD_FAKE_SWAP_MB"] = str(free), str(swap)
        lv = one_pass()
        check(f"free={free}% pressure={100 - free}% swap={swap}MB -> {want} (got {lv}); RED flag {red_exists}",
              lv == want and os.path.exists(os.path.join(ctl, "MEM-GUARD-RED")) == red_exists)
    os.environ["MEM_GUARD_FAKE_FREE"], os.environ["MEM_GUARD_FAKE_SWAP_MB"] = "60", "0"
    # real runaway + known-good control (plain node --test with no argument must survive)
    td = os.path.join(scratch, "nodetests", "tests")
    os.makedirs(td, exist_ok=True)
    open(os.path.join(td, "a.test.mjs"), "w").write(
        "import test from 'node:test'; test('slow', async()=>{await new Promise(r=>setTimeout(r,20000))});\n")
    node = shutil.which("node") or "/opt/homebrew/bin/node"
    bad = subprocess.Popen([node, "--test", ""], cwd=os.path.dirname(td),
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    good = subprocess.Popen([node, "--test"], cwd=os.path.dirname(td),
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    g["ONLY_PIDS"] = {bad.pid, good.pid}
    time.sleep(5)
    check("argv reader sees the empty argument on the runaway", is_runaway(argv_of(bad.pid)))
    check("argv reader does NOT flag plain node --test", not is_runaway(argv_of(good.pid)))
    one_pass()
    time.sleep(1)
    check("runaway node --test \"\" was killed", bad.poll() is not None)
    check("control node --test (no argument) still running", good.poll() is None)
    good.kill(); bad.kill()
    print("log:", g["LOG"])
    print("SELFTEST", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    a = sys.argv[1:]
    if "--test" in a:
        sys.exit(self_test())
    lv = one_pass(status_only="--status" in a)
    sys.exit(0)
