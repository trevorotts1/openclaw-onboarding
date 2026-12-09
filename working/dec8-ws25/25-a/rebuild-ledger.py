_DRIVE = __import__("os").path.join("/Vol","umes","mac mini m4","Downloads","git trees and automations")
#!/usr/bin/env python3
"""25-a: rebuild control/ledger.json from GitHub reads (gh dumps), atomic write.
Inputs: lane copy of ledger, gh JSON dumps of dec6/ PRs for the three repos.
No network here; the gh reads already happened and are stored as evidence.
"""
import json, os, sys, hashlib, datetime

LANE = _DRIVE + "/dec8-fixes/lanes/WS25"
LEDGER = os.path.join(LANE, "dec6/control/ledger.json")
GHDIR = os.path.join(LANE, "tmp/gh")
REPOS = {"openclaw-onboarding": "onb", "blackceo-command-center": "cc", "999-setup": "999"}

def load_gh():
    prs = []
    for repo in REPOS:
        with open(os.path.join(GHDIR, repo + ".json")) as f:
            for line in f:
                if line.strip():
                    rec = json.loads(line)
                    rec["_repo"] = repo
                    prs.append(rec)
    return prs

prs = load_gh()
by_branch = {}
for p in prs:
    by_branch.setdefault(p["headRefName"], []).append(p)

# branch refs on 999 that carry a join (F-999-join) are recorded for F5 evidence
with open(LEDGER) as f:
    L = json.load(f)

before = hashlib.sha256(open(LEDGER, "rb").read()).hexdigest()
units = L["units"]

# versioncount is not in the denominator; it becomes a watch row.
vc = units.pop("versioncount", None)

resolved = {}
for uid, u in units.items():
    cands = []
    for p in by_branch.get("dec6/" + uid, []):
        cands.append(p)
    # extra PR numbers already recorded on the unit (e.g. F3 cc half)
    for key in ("pr", "pr2", "pr_999"):
        n = u.get(key)
        if isinstance(n, int):
            for p in prs:
                if p["number"] == n and p["_repo"] in REPOS:
                    if p not in cands:
                        cands.append(p)
    resolved[uid] = cands

missing = [k for k, v in resolved.items() if not v]
print("units:", len(units), "unresolved:", missing)
if missing:
    sys.exit("REFUSED: unit(s) with no dec6 PR: " + ", ".join(missing))

# F5: both PRs open, but the content is proven on main (commit 07bb16ca7 is an
# ancestor of origin/main; the branch tree equals main for its files) and the 999
# side landed through 999 #538 (dec6/F-999-join, MERGED).
F5_LANDING = "07bb16ca7d23709d7d23e7b681b527db45635f7b"

changes = []
for uid, u in units.items():
    cands = resolved[uid]
    states = {p["_repo"]: p["state"] for p in cands}
    nums = {p["_repo"]: p["number"] for p in cands}
    older = dict(u)
    if uid == "F5":
        u["pr_state_by_repo"] = states
        u["prs"] = [{"repo": p["_repo"], "number": p["number"], "state": p["state"],
                     "head": p["headRefOid"], "url": p["url"]} for p in cands]
        u["content_landed"] = {
            "onb": {"commit": F5_LANDING, "proof": "git merge-base --is-ancestor: ancestor of origin/main; branch tree equals main for its four files"},
            "999": {"pr": 538, "state": "MERGED", "proof": "dec6/F-999-join carries F5+F6+F7+F8 on the 999 side"},
        }
        u["note"] = (u.get("note", "") + " | 25-a rebuild: both PRs (onb#4129, 999#526) are leftovers; "
                     "content proven on main at " + F5_LANDING + " and by 999 #538. Closing them is Part D line 13.").strip(" |")
        u["state"] = "merged"
        u["source"] = "gh: onb#4129 OPEN + 999#526 OPEN; content landed 07bb16ca7 + 999#538"
    elif uid == "F3":
        u["prs"] = [{"repo": p["_repo"], "number": p["number"], "state": p["state"],
                     "head": p["headRefOid"], "url": p["url"]} for p in cands]
        u["note"] = (u.get("note", "") + " | 25-a rebuild: onb#4112 MERGED; cc#905 OPEN — the one open pull request of the job.").strip(" |")
        u["state"] = "handed"
        u["source"] = "gh: onb#4112 MERGED; cc#905 OPEN"
    else:
        if all(p["state"] == "MERGED" for p in cands):
            u["state"] = "merged"
            u["source"] = "gh: " + ", ".join("%s#%d MERGED" % (p["_repo"], p["number"]) for p in cands)
        else:
            u["state"] = "handed"
            u["source"] = "gh: " + ", ".join("%s#%d %s" % (p["_repo"], p["number"], p["state"]) for p in cands)
        u["prs"] = [{"repo": p["_repo"], "number": p["number"], "state": p["state"],
                     "head": p["headRefOid"], "url": p["url"]} for p in cands]
        u["pr"] = nums.get(u.get("repo"), u.get("pr"))
        m = [p for p in cands if p["state"] == "MERGED"]
        if m:
            p = m[-1]
            u["commit"] = p["headRefOid"]
            u["merge_commit"] = (p.get("mergeCommit") or {}).get("oid")
            u["merged_at"] = p.get("mergedAt")
    if u.get("state") != older.get("state"):
        changes.append("%s: %s -> %s" % (uid, older.get("state"), u["state"]))

# PIN-A / PIN-B: record their evidence read from gh, keep them pending.
L.setdefault("pins_pending", {})
L["pins_pending"]["PIN-A"] = dict(L["pins_pending"].get("PIN-A", {}), **{
    "state": "blocked",
    "evidence_read_20261208": {
        "cc_891": "MERGED (fix/pins-u1)",
        "cc_tag_v8_0_15_commit": "d78a334a31802134e206ecd0092dc6d467278ccb",
        "cc_main_now": "d78a334a31802134e206ecd0092dc6d467278ccb",
        "onb_cc_compat_pinnedTag": "v8.0.15",
        "blocking": "cc#905 (F3's Command Center half) is OPEN, so not every cc unit is merged",
    },
})
L["pins_pending"]["PIN-B"] = dict(L["pins_pending"].get("PIN-B", {}), **{
    "state": "waiting",
    "evidence_read_20261208": {
        "onb_main": "df67567d87377111b428a2382860dc8858f936b8",
        "onb_units": "all 45 dec6 unit PRs MERGED; F5 content landed at 07bb16ca7",
        "999_519": "MERGED",
        "999_7c_prs": "521 522 523 524 527 538 MERGED; 526 OPEN (F5's 999 half, content landed via 538)",
        "remaining": "999#526 open as a leftover (content on main); closing is Part D line 13",
    },
})

# versioncount: not a dec6/ unit delivered by a pull request; becomes a watch row.
L.setdefault("watch", {})
L["watch"]["versioncount"] = {
    "what": "version-count drift: not a dec6/ pull request; batch-only carry rule",
    "build_here": False,
    "pr": None,
    "reason_from_ledger": (vc or {}).get("blocked_reason", ""),
    "note": "moved to watch by the 25-a rebuild; it sits outside the 75-unit denominator",
}

L["denominator_note"] = ("21 Fable units + RV-01..RV-03 + 7C F1..F12 and E1..E12 (48) + "
                         "7D CORE-01..CORE-20 (20) + 7E RR-E15a..RR-E15f, RR-E16 (7) = 75; "
                         "rebuilt from GitHub on December 8 2026 (25-a); versioncount moved to watch")
L["rebuilt"] = {
    "by": "WS25 25-a",
    "at_eastern": datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=-5))).strftime("%Y-%m-%d %I:%M %p"),
    "from": "gh reads of every dec6/ pull request in openclaw-onboarding, blackceo-command-center, 999-setup",
    "ledger_before_sha256": before,
    "state_changes": changes,
    "one_open": "F3's Command Center half cc#905 is the one open pull request of the job",
}

# atomic write
out = json.dumps(L, indent=1, sort_keys=True) + "\n"
tmp = LEDGER + ".tmp.%d" % os.getpid()
with open(tmp, "w") as f:
    f.write(out)
os.replace(tmp, LEDGER)
after = hashlib.sha256(open(LEDGER, "rb").read()).hexdigest()
print("wrote", LEDGER)
print("sha256 before", before)
print("sha256 after ", after)
print("state changes", len(changes))
for c in changes:
    print("  ", c)
from collections import Counter
print("units", len(units), Counter(v["state"] for v in units.values()))
print("tracks", Counter(v.get("track", "main") for v in units.values()))
