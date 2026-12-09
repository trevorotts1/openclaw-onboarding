#!/usr/bin/env python3
"""Q9: a "known red" check may be ignored only until its fix lands, then the ignore must come off.

Trevor (Dec 8, row Q9): "The 'known red' pairing check is ignored only until pull
request 4151 lands." The ignore itself is not in any repository: it is the
`ignore_checks` list of the operator Mac's batch-merger profiles
(~/.claude/skills/batch-merger/scripts/profiles.json, profile
trevorotts1/blackceo-command-center). Nothing in a repo can therefore retire it,
and nothing did: 4151's content landed as an upgraded duplicate on onboarding
main (421b76d55, the DONE-D LINK-7 heal) and the paired job has been green on
Command Center main since, while the ignore stayed on.

This tool makes the ignore self-retiring in the one place both facts are
visible. It never writes anything and never changes a setting.

  --declared FILE   which ignore entries are temporary, and what proves them
                    landed (working/dec8-q9/temporary-ignores.json format).
  --profiles FILE   the profiles.json to read (default: the live operator file).
  --history FILE    recorded main-run job conclusions, newest first:
                    {"repo": ..., "runs": [{"databaseId":.., "headSha":..,
                     "jobs": [{"name":.., "conclusion":..}]}, ...]}
  --gh              build the history from GitHub instead (gh is already logged
                    in). Read-only: `gh run list` and `gh run view`.

Verdict for every live ignore entry:
  EXPIRED       declared temporary and its check SUCCEEDS on the newest main
                run (the ignore is not doing work; it must be removed)
  JUSTIFIED     declared temporary and its check is red on the newest main run
  PERMANENT     declared permanent (Trevor ordered it to stay)
  UNCLASSIFIED  live entry that no declaration covers (unread is never a pass)
  RETIRED       declared temporary and no longer present in the live file
                (the desired end state after the entry is removed)

Exit: 0 nothing expired and nothing unclassified, 1 something EXPIRED,
2 something UNREAD or UNCLASSIFIED (and nothing expired). A check that is
absent, skipped or cancelled on the newest run is UNREAD, never green.
"""
import argparse
import json
import os
import subprocess
import sys

LIVE_PROFILES = os.path.expanduser("~/.claude/skills/batch-merger/scripts/profiles.json")
HERE = os.path.dirname(os.path.abspath(__file__))
DECLARED = os.path.join(HERE, "temporary-ignores.json")
BAD = ("failure", "timed_out", "startup_failure")
UNREAD_CONCL = ("cancelled", "skipped", "neutral", "stale", None, "")


def load(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def job_conclusion(run, name):
    for job in run.get("jobs") or []:
        if job.get("name") == name:
            return job.get("conclusion")
    return "__absent__"


def gh_history(repo, workflow, limit):
    """Newest `limit` main runs of the workflow, each with its job conclusions."""
    try:
        out = subprocess.run(
            ["gh", "run", "list", "--repo", repo, "--branch", "main",
             "--workflow", workflow, "--limit", str(limit),
             "--json", "databaseId,headSha,conclusion,createdAt"],
            capture_output=True, text=True, timeout=120,
        )
        if out.returncode != 0:
            return None
        runs = json.loads(out.stdout or "[]")
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    built = []
    for r in runs:
        try:
            v = subprocess.run(
                ["gh", "run", "view", str(r["databaseId"]), "--repo", repo,
                 "--json", "jobs"],
                capture_output=True, text=True, timeout=120,
            )
            jobs = json.loads(v.stdout).get("jobs") if v.returncode == 0 else None
            if jobs is None:
                return None
        except (OSError, subprocess.SubprocessError, ValueError):
            return None
        built.append({"databaseId": r["databaseId"], "headSha": r.get("headSha"),
                      "jobs": [{"name": j.get("name"), "conclusion": j.get("conclusion")}
                               for j in jobs]})
    return {"repo": repo, "runs": built}


def verdict_for(entry, profiles, history):
    repo, check = entry["repo"], entry["check"]
    prof = (profiles or {}).get(repo) or {}
    live = prof.get("ignore_checks") or []
    if check not in live:
        return {"repo": repo, "check": check, "verdict": "RETIRED",
                "why": "the live profile no longer ignores it"}
    if entry.get("kind") != "temporary":
        return {"repo": repo, "check": check, "verdict": "PERMANENT",
                "why": entry.get("reason") or "declared permanent"}
    if not history or not history.get("runs"):
        return {"repo": repo, "check": check, "verdict": "UNREAD",
                "why": "no main-run history was read"}
    newest = history["runs"][0]
    concl = job_conclusion(newest, check)
    run = {"databaseId": newest.get("databaseId"), "headSha": newest.get("headSha")}
    if concl == "__absent__":
        return {"repo": repo, "check": check, "verdict": "UNREAD", "run": run,
                "why": "the check does not appear on the newest main run"}
    if concl in UNREAD_CONCL:
        return {"repo": repo, "check": check, "verdict": "UNREAD", "run": run,
                "why": "newest main conclusion is %r" % (concl,)}
    if concl == "success":
        return {"repo": repo, "check": check, "verdict": "EXPIRED", "run": run,
                "why": "the check succeeds on main; the ignore is no longer doing work"}
    if concl in BAD:
        return {"repo": repo, "check": check, "verdict": "JUSTIFIED", "run": run,
                "why": "the check is %r on main; the ignore is doing real work" % (concl,)}
    return {"repo": repo, "check": check, "verdict": "UNREAD", "run": run,
            "why": "unrecognised conclusion %r" % (concl,)}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--profiles", default=LIVE_PROFILES)
    ap.add_argument("--declared", default=DECLARED)
    ap.add_argument("--history")
    ap.add_argument("--gh", action="store_true", help="read main-run history from GitHub")
    ap.add_argument("--limit", type=int, default=1, help="main runs to read (default 1)")
    ap.add_argument("--json", action="store_true", dest="as_json")
    a = ap.parse_args(argv)

    profiles = load(a.profiles)
    declared = load(a.declared)
    if profiles is None:
        print("UNREAD profiles.json: %s" % a.profiles)
        return 2
    if declared is None:
        print("UNREAD declaration: %s" % a.declared)
        return 2
    entries = declared.get("ignores") or []

    results = []
    for entry in entries:
        history = None
        if entry.get("kind") == "temporary":
            if a.history:
                history = load(a.history)
            elif a.gh:
                history = gh_history(entry["repo"], entry.get("workflow") or "qc-cc.yml", a.limit)
                if history is None:
                    history = {}
        results.append(verdict_for(entry, profiles, history))

    # every live ignore must be declared; an unclassified entry is never a pass
    known = {(e.get("repo"), e.get("check")) for e in entries}
    for repo, prof in (profiles or {}).items():
        if not isinstance(prof, dict):
            continue
        for check in prof.get("ignore_checks") or []:
            if (repo, check) not in known:
                results.append({"repo": repo, "check": check, "verdict": "UNCLASSIFIED",
                                "why": "no declaration covers this ignore entry"})

    if a.as_json:
        print(json.dumps({"results": results}, indent=1))
    else:
        for r in results:
            tail = ""
            if r.get("run"):
                tail = " [run %s @ %s]" % (r["run"].get("databaseId"), (r["run"].get("headSha") or "")[:10])
            print("%-12s %s :: %s%s" % (r["verdict"], r["repo"], r["check"], tail))
            if r["verdict"] != "PERMANENT":
                print("             %s" % r["why"])

    if any(r["verdict"] == "EXPIRED" for r in results):
        return 1
    if any(r["verdict"] in ("UNREAD", "UNCLASSIFIED") for r in results):
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
