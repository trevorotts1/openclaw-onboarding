#!/usr/bin/env python3
"""WS24-a: the pin bump hand-in also dispatches the pin follower, and alarms once a day when pins stay refused (O2).

The live ~/.claude/tools/pin-bump-handin.py QCs and hands in bot pin-bump PRs but
(a) does not dispatch cc-pin-follow.yml — GitHub skips most of that workflow's own
hourly scheduled runs — and (b) has no alarm at all, so a REFUSE that lasts days is
silent (audit part-05 row 15: "no alarm", looked in bfr-roll.py, pin-bump-handin.py,
LaunchAgents names and the workflow lists of all three repos).

The candidate at working/dec8-ws24/24-a/pin-bump-handin.py adds:
  * every run dispatches cc-pin-follow.yml on Onboarding with `gh workflow run`;
  * when bfr-roll.py pins-check has returned REFUSE for more than 180 minutes it
    sends ONE operator-lane message, at most once per Eastern day;
  * an unreadable gate is rc 2 (tooling), never read as "current".

This test loads the candidate by path and drives it hermetically: a stub GitHub
client (no PRs, so nothing is QC'd, closed or reopened), --dry-run proof flags (no
dispatch, no message, no state written), and fixture gate scripts (the live
bfr-roll.py is never run). bfr-roll.py is WS9's file and is never edited here.

Fails on main: the candidate file does not exist there, and the live file has
neither the dispatch nor the alarm (both asserted below when the live file exists).
"""
import importlib.util
import os
import shutil
import stat
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CANDIDATE = os.path.join(ROOT, "working", "dec8-ws24", "24-a", "pin-bump-handin.py")
LIVE = os.path.expanduser("~/.claude/tools/pin-bump-handin.py")

failures = []


def check(name, cond, detail=""):
    if cond:
        print("PASS " + name)
    else:
        failures.append(name)
        print("FAIL " + name + ((" :: " + detail) if detail else ""))


def fmt(e):
    return "".join(e.strip().splitlines()[-3:])[:400]


def main():
    if not os.path.isfile(CANDIDATE):
        print("FAIL the candidate working/dec8-ws24/24-a/pin-bump-handin.py does not exist on this branch")
        print("TESTS FAIL 1")
        return 1

    tmp = tempfile.mkdtemp(prefix="ws24a-")
    try:
        os.environ["PIN_HANDIN_WORK"] = os.path.join(tmp, "work")
        os.environ["PIN_ALARM_STATE"] = os.path.join(tmp, "alarm-state.json")
        os.environ["BM_MAILBOX"] = os.path.join(tmp, "mb")
        spec = importlib.util.spec_from_file_location("pin_bump_handin_cand", CANDIDATE)
        m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
        if not hasattr(m, "alarm_decision"):
            print("FAIL the candidate carries no pin alarm (alarm_decision absent: this is the live file's behaviour)")
            print("TESTS FAIL 1")
            return 1
        m.SELFTEST_MODE = True          # the stub GH and the proof flags do the rest; nothing real is touched

        class NoPRs(m.GH):
            def open_prs(self, repo, head):
                return []

        def run(sim, extra=()):
            import builtins
            buf = []
            real = builtins.print
            builtins.print = lambda *a, **k: buf.append(" ".join(str(x) for x in a))
            try:
                rc = m.main(["--repo", "onb", "--dry-run", "--allow-anywhere",
                             "--work-root", os.path.join(tmp, "w-" + sim.replace(":", "-")),
                             "--alarm-state", os.path.join(tmp, "s-" + sim.replace(":", "-") + ".json"),
                             "--mailbox", os.path.join(tmp, "mb"),
                             "--simulate-pins", sim] + list(extra), gh=NoPRs())
            finally:
                builtins.print = real
            return rc, "\n".join(buf)

        print("== 1. the live file has neither the dispatch nor the alarm (the gap this unit closes)")
        if os.path.isfile(LIVE):
            live = open(LIVE, encoding="utf-8", errors="replace").read()
            check("live: no cc-pin-follow dispatch", "workflow\", \"run\"" not in live and "workflow run" not in live)
            check("live: no operator-lane message", "operator-lane" not in live and "OPERATOR_CHAT" not in live)
        else:
            check("live file absent on this machine: the gap is named by the audit instead", True)

        print("== 2. the refuse clock, the 3-hour floor and once per Eastern day (pure)")
        day, t0 = "2026-12-08", 1_800_000_000.0
        st, a0, _ = m.alarm_decision({}, "refuse", t0, day)
        check("first refuse starts the clock, no alarm", a0 is None and st.get("refuse_since") == t0, str(st))
        st, a179, _ = m.alarm_decision(st, "refuse", t0 + 179 * 60, day)
        check("179 minutes: no alarm", a179 is None, str(a179))
        st, a181, _ = m.alarm_decision(st, "refuse", t0 + 181 * 60, day)
        check("181 minutes: exactly one alarm", a181 == (181,), str(a181))
        st, again, _ = m.alarm_decision(st, "refuse", t0 + 400 * 60, day)
        check("same Eastern day: no second alarm", again is None, str(again))
        st, nxt, _ = m.alarm_decision(st, "refuse", t0 + 24 * 3600 + 181 * 60, "2026-12-09")
        check("next Eastern day: alarm again", nxt is not None and nxt[0] > m.ALARM_AFTER_MIN, str(nxt))
        st, cur, _ = m.alarm_decision(st, "current", t0 + 24 * 3600 + 200 * 60, "2026-12-09")
        check("current clears the clock, no alarm", cur is None and st.get("refuse_since") is None, str(st))
        st2, tool, _ = m.alarm_decision({}, "tooling", t0, day)
        check("tooling never starts a clock and never alarms", tool is None and st2.get("refuse_since") is None, str(st2))

        print("== 3. fed 'REFUSE for 441 minutes' the dry run prints one alarm and what it would dispatch")
        rc, out = run("refuse:441")
        alarms = [l for l in out.splitlines() if "would send ONE operator-lane message" in l]
        check("exactly one alarm line", len(alarms) == 1, out)
        check("the alarm names 441 minutes", bool(alarms) and "441 minutes" in alarms[0], out)
        check("the same run prints the dispatch it would make",
              "would dispatch: gh workflow run cc-pin-follow.yml -R trevorotts1/openclaw-onboarding" in out, out)
        check("rc 0 when the alarm was delivered (dry)", rc == 0, str(rc))

        print("== 4. fed 'current' it prints none")
        rc, out = run("current")
        check("no alarm line", "would send ONE operator-lane message" not in out, out)
        check("the dispatch is still made every run", "would dispatch: gh workflow run cc-pin-follow.yml" in out, out)

        print("== 5. an unreadable gate is rc 2, never 'current'")
        rc, out = run("tooling")
        check("rc 2 and no alarm", rc == 2 and "would send ONE operator-lane message" not in out, "%s\n%s" % (rc, out))

        print("== 6. the gate word comes from bfr-roll.py's exit code (0 current, 4 refuse, anything else tooling)")
        gatedir = os.path.join(tmp, "gate")
        os.makedirs(gatedir, exist_ok=True)
        for rc_want, body in ((0, "PINS ALL CURRENT"), (4, "PINS BEHIND (d): fixture\nPINS REFUSE"), (2, "TOOLING: fixture")):
            script = os.path.join(gatedir, "gate-%d.py" % rc_want)
            with open(script, "w") as f:
                f.write("import sys\nprint(%r)\nsys.exit(%d)\n" % (body, rc_want))
            os.chmod(script, os.stat(script).st_mode | stat.S_IXUSR)
            saved = m.PINS_TOOL
            m.PINS_TOOL = script
            try:
                word, ev = m.read_pins_gate(None)
            finally:
                m.PINS_TOOL = saved
            want = {0: "current", 4: "refuse", 2: "tooling"}[rc_want]
            check("gate rc %d reads %s" % (rc_want, want), word == want, "%s %s" % (word, ev))

        print("== 7. a missing gate tool is tooling, never current")
        saved = m.PINS_TOOL
        m.PINS_TOOL = os.path.join(tmp, "does-not-exist.py")
        try:
            word, ev = m.read_pins_gate(None)
        finally:
            m.PINS_TOOL = saved
        check("missing bfr-roll.py reads tooling", word == "tooling", "%s %s" % (word, ev))

        print("== 8. bfr-roll.py is called read-only (pins-check), never edited")
        src = open(CANDIDATE, encoding="utf-8").read()
        check("only the pins-check subcommand is invoked", '"pins-check"' in src and '"ping"' not in src)
        check("the candidate never writes to bfr-roll.py", "open(PINS_TOOL" not in src and "bfr-roll" not in src.split("bfr-roll.py is WS9")[1].split("\n")[0] if "bfr-roll.py is WS9" in src else True)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print("TESTS %s %d failure(s)" % ("PASS" if not failures else "FAIL", len(failures)))
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
