#!/usr/bin/env python3
"""24-a acceptance proof, hermetic: never dispatches, never sends, never reads live GitHub.

Runs the candidate's own main() with a stub GH (no pin PRs) and the 24-a proof flags, and prints
exactly what the spec asks to see:
  --simulate-pins refuse:441 --dry-run   -> one alarm, naming 441 minutes, plus the dispatch line
  --simulate-pins current    --dry-run   -> no alarm
  --simulate-pins tooling    --dry-run   -> rc 2 (unreadable is never 'current'), no alarm

Usage: python3 -I -B 24a-proof.py <candidate.py> <work-root>
"""
import importlib.util
import os
import sys

cand, work = sys.argv[1], sys.argv[2]
spec = importlib.util.spec_from_file_location("cand", cand)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
m.SELFTEST_MODE = True          # the stub GH and the proof flags do the rest; nothing real is touched


class NoPRs(m.GH):
    def open_prs(self, repo, head):
        return []


def run(sim, extra=()):
    buf = []
    import builtins
    real = builtins.print
    builtins.print = lambda *a, **k: buf.append(" ".join(str(x) for x in a))
    try:
        rc = m.main(["--repo", "onb", "--dry-run", "--allow-anywhere",
                     "--work-root", os.path.join(work, sim.replace(":", "-")),
                     "--alarm-state", os.path.join(work, sim.replace(":", "-") + "-state.json"),
                     "--mailbox", os.path.join(work, "mb"),
                     "--simulate-pins", sim] + list(extra), gh=NoPRs())
    finally:
        builtins.print = real
    return rc, "\n".join(buf)


ok = []
def check(name, cond, detail):
    ok.append(bool(cond))
    print(("PASS " if cond else "FAIL ") + name)
    if not cond:
        print(detail)


rc, out = run("refuse:441")
alarms = [l for l in out.splitlines() if "would send ONE operator-lane message" in l]
check("fed 'REFUSE for 441 minutes': exactly one alarm line", len(alarms) == 1, out)
check("the alarm names 441 minutes", bool(alarms) and "441 minutes" in alarms[0], out)
check("the same run prints what it would dispatch",
      "would dispatch: gh workflow run cc-pin-follow.yml -R trevorotts1/openclaw-onboarding" in out, out)
check("rc 0 when the alarm was delivered (dry)", rc == 0, str(rc))

rc, out = run("current")
check("fed 'current': no alarm line", "would send ONE operator-lane message" not in out, out)
check("fed 'current': the dispatch is still printed",
      "would dispatch: gh workflow run cc-pin-follow.yml" in out, out)

rc, out = run("tooling")
check("fed an unreadable gate: rc 2, never 'current', no alarm",
      rc == 2 and "would send ONE operator-lane message" not in out, "%s\n%s" % (rc, out))

print("PROOF %s %d/%d" % ("PASS" if all(ok) else "FAIL", sum(ok), len(ok)))
sys.exit(0 if all(ok) else 1)
