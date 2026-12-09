#!/usr/bin/env python3
"""WS24-g (R11): the token meter says UNDETERMINED when the ledger shows built units and the
meter finds 0 build rows; it never prints "build 0" as a fact.

The audit (row R11): "it now prints 'build 0' where it should say it cannot tell".
Today's real files do exactly that: the ledger holds 54 handed units stamped after the
5:03 PM December 6 cache-order window opened, and the meter's build role matches none of
them, so the ratio line reads "n/a (build 0)" and the exit is 0.

This test runs the candidate at working/dec8-ws24/24-g/token-meter.py against fixture job
folders and fixture transcripts under $TMPDIR. Nothing live is written: the fixtures are
copies, and the 9Router read stays read-only (its own line is not asserted here).

Fails on main: the candidate file does not exist there.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import traceback

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CANDIDATE = os.path.join(ROOT, "working", "dec8-ws24", "24-g", "token-meter.py")

failures = []


def check(name, cond, detail=""):
    if cond:
        print("PASS " + name)
    else:
        failures.append(name)
        print("FAIL " + name + ((" :: " + detail) if detail else ""))


def run_meter(job, transcripts, tmp):
    env = dict(os.environ)
    env["TOKEN_METER_TRANSCRIPTS"] = transcripts
    env["TMPDIR"] = tmp
    p = subprocess.run([sys.executable, "-I", CANDIDATE, job], capture_output=True, text=True, env=env)
    return p.stdout, p.returncode


def write_json(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as fh:
        json.dump(obj, fh)


def make_job(tmp, name, window_epoch, units):
    """A job folder with a window file at window_epoch and a ledger holding `units`.
    unit tuple: (id, state, handin_at or None, hand_at or None)."""
    job = os.path.join(tmp, name)
    ctl = os.path.join(job, "control")
    os.makedirs(ctl, exist_ok=True)
    for f in ("ORDER-CACHE-20261206.md", "JOB-START"):
        p = os.path.join(ctl, f)
        with open(p, "w") as fh:
            fh.write("fixture\n")
        os.utime(p, (window_epoch, window_epoch))
    write_json(os.path.join(ctl, "OWNER.json"), {"owner_session": "sess-0001"})
    write_json(os.path.join(ctl, "runs.json"), {"runs": []})
    write_json(os.path.join(ctl, "ledger.json"), {"units": {
        k: {"state": s, "handin": ({"at": at} if at else {}), "hand_at": ha}
        for k, s, at, ha in units}})
    return job


def make_transcripts(tmp, name, rows):
    """rows: list of (role_description_or_None, timestamp_utc_string). None = main session."""
    tdir = os.path.join(tmp, name)
    sub = os.path.join(tdir, "sess-0001", "subagents")
    os.makedirs(sub, exist_ok=True)
    with open(os.path.join(tdir, "sess-0001.jsonl"), "w") as fh:
        for desc, ts in rows:
            if desc is not None:
                continue
            fh.write(json.dumps({"type": "assistant", "timestamp": ts,
                                 "message": {"id": "m-" + ts, "model": "deepseek-chain",
                                             "usage": {"input_tokens": 1000, "cache_read_input_tokens": 9000}}}) + "\n")
    n = 0
    for desc, ts in rows:
        if desc is None:
            continue
        n += 1
        with open(os.path.join(sub, "agent-%d.jsonl" % n), "w") as fh:
            fh.write(json.dumps({"type": "assistant", "timestamp": ts,
                                 "message": {"id": "m-" + ts + desc, "model": "deepseek-chain",
                                             "usage": {"input_tokens": 1000, "cache_read_input_tokens": 9000}}}) + "\n")
        write_json(os.path.join(sub, "agent-%d.meta.json" % n), {"description": desc})
    now = time.time()
    for dirpath, _, files in os.walk(tdir):
        for f in files:
            os.utime(os.path.join(dirpath, f), (now, now))
    return tdir


def ratio_line(out):
    return [l for l in out.splitlines() if "QC+fix vs build since the cache order" in l]


def main():
    if not os.path.exists(CANDIDATE):
        print("FAIL candidate missing: " + CANDIDATE)
        print("SELFTEST FAIL")
        return 1
    tmp = tempfile.mkdtemp(prefix="24g.", dir=os.environ.get("TMPDIR") or None)
    try:
        # Window opens 4:00 PM Eastern December 8 2026 = 21:00 UTC (a past instant; the
        # meter drops any file older than the window).
        window = 1796763600  # 2026-12-08T21:00:00Z
        before = "3:00 PM Eastern, December 8 2026"
        inside = "4:30 PM Eastern, December 8 2026"
        tr_check_only = make_transcripts(tmp, "tr1", [(None, "2026-12-08T21:10:00"),
                                                      ("Check: verify", "2026-12-08T21:20:00")])

        # Case 1 (the R11 case): one unit handed inside the window; no build rows anywhere.
        job1 = make_job(tmp, "job1", window, [("U1", "handed", inside, None)])
        out1, rc1 = run_meter(job1, tr_check_only, tmp)
        l1 = ratio_line(out1)
        check("UNDETERMINED on the R11 case", bool(l1) and "UNDETERMINED" in l1[0], "\n".join(l1))
        check("names the ledger unit it saw", bool(l1) and "U1" in l1[0], "\n".join(l1))
        check("never prints 'build 0'", "build 0" not in out1)
        check("exit 2 on the R11 case", rc1 == 2, "rc=%d" % rc1)

        # Case 2: the same window, unit handed BEFORE it - a real zero stays a zero.
        job2 = make_job(tmp, "job2", window, [("U2", "handed", before, None)])
        out2, rc2 = run_meter(job2, tr_check_only, tmp)
        l2 = ratio_line(out2)
        check("a unit outside the window does not trigger UNDETERMINED",
              bool(l2) and "UNDETERMINED" not in l2[0], "\n".join(l2))
        check("exit 0 when the zero is real", rc2 == 0, "rc=%d" % rc2)

        # Case 3: build rows present in the window - a real ratio, as today.
        job3 = make_job(tmp, "job3", window, [("U3", "handed", inside, None)])
        tr_build = make_transcripts(tmp, "tr3", [("Build: unit U3", "2026-12-08T21:15:00"),
                                                 (None, "2026-12-08T21:16:00")])
        out3, rc3 = run_meter(job3, tr_build, tmp)
        l3 = ratio_line(out3)
        check("build rows present -> a real ratio, not UNDETERMINED",
              bool(l3) and "to 1" in l3[0], "\n".join(l3))
        check("exit 0 when the meter can measure", rc3 == 0, "rc=%d" % rc3)

        # Case 4: a blocked unit is not "built" - no UNDETERMINED demand from it.
        job4 = make_job(tmp, "job4", window, [("U4", "blocked", inside, None)])
        out4, rc4 = run_meter(job4, tr_check_only, tmp)
        l4 = ratio_line(out4)
        check("a blocked unit does not demand UNDETERMINED",
              bool(l4) and "UNDETERMINED" not in l4[0], "\n".join(l4))
        check("exit 0 with only a blocked unit", rc4 == 0, "rc=%d" % rc4)

        # Case 5: an undated hand_at ("11:11") is skipped, never guessed into the window.
        job5 = make_job(tmp, "job5", window, [("U5", "handed", None, "11:11")])
        out5, rc5 = run_meter(job5, tr_check_only, tmp)
        l5 = ratio_line(out5)
        check("an undated hand_at is not counted as built-in-window",
              bool(l5) and "UNDETERMINED" not in l5[0], "\n".join(l5))

        # Case 6: the original output shape is untouched.
        check("TOKENS line preserved", any(l.startswith("TOKENS ") for l in out1.splitlines()))
        check("turn-caps line preserved", any(l.startswith("Turn caps ") for l in out1.splitlines()))
        check("measured line preserved", any(l.startswith("Measured from ") for l in out1.splitlines()))
        # The fail side on main is structural (candidate absent); the live-file comparison
        # against today's real job folder is the acceptance run in the ticket, not a test here:
        # the unmodified file reads the real ~/.claude root and cannot be pointed at fixtures.

        print("SELFTEST", "PASS" if not failures else "FAIL")
        return 0 if not failures else 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        traceback.print_exc()
        print("SELFTEST FAIL")
        sys.exit(1)
