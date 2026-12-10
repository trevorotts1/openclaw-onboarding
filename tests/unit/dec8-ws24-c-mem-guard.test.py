#!/usr/bin/env python3
"""WS24-c: the memory guard goes RED only above 90 percent pressure; swap never blocks.

Trevor's rule (Dec 6, DEC6:3108-3124, 3686): memory pressure above 90 percent
is the ONLY condition; "DONT BE TO AGRESSIVE". Pressure = 100 minus the free
percentage `memory_pressure -Q` prints (DEC6:3112, 3126). The swap figure is
reported, never a stop. The live ~/.claude/tools/mem-guard.py blocked launches
at 50 percent pressure on a swap rule (21 GB > 13 GB) that no order created.

This test runs the candidate at working/dec8-ws24/24-c/mem-guard.py against
fake readings in a temp job folder under $TMPDIR. It touches nothing live: the
module is loaded by path, MEM_GUARD_NOTIFY=0, and ONLY_PIDS is emptied so the
runaway killer cannot signal a real process.

Fails on main: the candidate file does not exist there.
"""
import contextlib
import importlib.util
import io
import os
import sys
import tempfile
import traceback

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CANDIDATE = os.path.join(ROOT, "working", "dec8-ws24", "24-c", "mem-guard.py")

failures = []


def check(name, cond, detail=""):
    if cond:
        print("PASS " + name)
    else:
        failures.append(name)
        print("FAIL " + name + ((" :: " + detail) if detail else ""))


def load_candidate(tmp):
    os.environ.update(
        MEM_GUARD_JOB=os.path.join(tmp, "job"),
        MEM_GUARD_LOG=os.path.join(tmp, "test.log"),
        MEM_GUARD_STATE=os.path.join(tmp, "state.json"),
        MEM_GUARD_NOTIFY="0",
    )
    os.makedirs(os.path.join(tmp, "job", "control"), exist_ok=True)
    spec = importlib.util.spec_from_file_location("mem_guard_candidate", CANDIDATE)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.ONLY_PIDS = set()  # never signal a real process from a test
    return mod


def level_for(mod, free, swap_mb):
    os.environ["MEM_GUARD_FAKE_FREE"] = str(free)
    os.environ["MEM_GUARD_FAKE_SWAP_MB"] = str(swap_mb)
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        lv = mod.one_pass()
    return lv, out.getvalue()


def main():
    check("candidate exists at working/dec8-ws24/24-c/mem-guard.py", os.path.isfile(CANDIDATE), CANDIDATE)
    if not os.path.isfile(CANDIDATE):
        print("SELFTEST FAIL")
        return 1

    tmp = tempfile.mkdtemp(prefix="ws24c-", dir=os.environ.get("TMPDIR"))
    mod = load_candidate(tmp)
    red = os.path.join(tmp, "job", "control", "MEM-GUARD-RED")

    # The rule: RED only above 90 pressure.
    check("threshold is Trevor's 90 percent", getattr(mod, "RED_PRESSURE", None) == 90,
          "RED_PRESSURE=%r" % getattr(mod, "RED_PRESSURE", None))
    check("no swap threshold constant survives",
          not any(n for n in ("RED_SWAP_MB", "CRIT_SWAP_MB", "CRIT_FREE", "RED_FREE") if hasattr(mod, n)))

    # The Dec 8 false red: 50 percent pressure with 21 GB of swap must NOT be red.
    lv, _ = level_for(mod, 50, 21504)
    check("free 50% swap 21 GB -> GREEN (was the false red)", lv == "GREEN", "got " + lv)
    check("RED flag is absent at 50 percent", not os.path.exists(red))

    # The swap figure still gets reported, marked as information only.
    os.environ["MEM_GUARD_FAKE_FREE"], os.environ["MEM_GUARD_FAKE_SWAP_MB"] = "50", "21504"
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        mod.one_pass(status_only=True)
    check("swap is printed for information", "swap 21504MB (info, never blocks)" in out.getvalue(),
          out.getvalue().strip())

    # No CRITICAL level and no CRITICAL flag file, at any reading.
    crit = os.path.join(tmp, "job", "control", "MEM-GUARD-CRITICAL")
    lv, _ = level_for(mod, 1, 65536)
    check("worst reading is RED, never CRITICAL", lv == "RED", "got " + lv)
    check("no CRITICAL flag is written", not os.path.exists(crit))

    # Trevor's own example from the order.
    lv, _ = level_for(mod, 8, 0)
    check("free 8% (pressure 92) -> RED", lv == "RED", "got " + lv)
    check("RED flag written at pressure 92", os.path.exists(red))

    # Boundary: 90 is not above 90.
    lv, _ = level_for(mod, 10, 0)
    check("free 10% (pressure 90) -> GREEN, the line is not crossed", lv == "GREEN", "got " + lv)
    lv, _ = level_for(mod, 9, 0)
    check("free 9% (pressure 91) -> RED", lv == "RED", "got " + lv)

    # Swap alone can never make it red, at any free percentage above the line.
    lv, _ = level_for(mod, 60, 65536)
    check("free 60% swap 64 GB -> GREEN", lv == "GREEN", "got " + lv)

    # Clearing: after a red reading, a healthy one clears the flag.
    lv, _ = level_for(mod, 60, 0)
    check("healthy reading clears the flag", lv == "GREEN" and not os.path.exists(red))

    print("SELFTEST", "PASS" if not failures else "FAIL")
    return 0 if not failures else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        traceback.print_exc()
        print("SELFTEST FAIL")
        sys.exit(1)
