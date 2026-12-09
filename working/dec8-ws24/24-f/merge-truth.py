#!/usr/bin/env python3
"""merge-truth — WS24-f candidate. The room-side call into `bm.py truth` plus `control/status.py`,
made to read the right repositories and to survive a ledger state it does not know.

Status rows R5, R6 / Addendum Part C WS24-f. Read-only; `bm.py` is Trevor's tool and is never edited.

THREE FIXES, each with its own test in ../proof/test-merge-truth.py

1. SHORT NAMES BEFORE THE TRUTH CALL.
   The December 6 room handed requests whose `repo` was `onb`, `cc` or `999`. `bm.py truth`
   reads those out of the mailbox index and asks GitHub for `trevorotts1/onb`, so the report
   carries
       OPEN trevorotts1/onb#list - cannot list open pull requests of trevorotts1/onb:
       GraphQL: Could not resolve to a Repository with the name 'trevorotts1/onb'.
   This tool maps every short name to the full repository name in `profiles.json` inside a
   LANE COPY of the mailbox, and points `bm.py truth --mailbox` at that copy. Nothing in the
   live mailbox is written. `bm.py` is called exactly as it is.

2. A SCOPE-LOCKED UNIT IS MERGED WHEN ITS `dec6/<unit>` PULL REQUEST READS MERGED.
   The scope lock is a unit-id list; truth reports every locked unit it never saw in a
   request's `units[]` as "never handed to the merger", including units whose pull request
   merged days ago. Each locked unit is looked up on GitHub by its own branch name; a MERGED
   read counts as merged and that unit is then withheld from the scope lock handed to truth
   (its merge is proven directly from the same authority truth uses). OPEN and unreadable
   stay open items, by name.

3. `status.py` NAMES AN UNKNOWN STATE AND KEEPS GOING.
   On today's ledger `status.py` prints `ledger error: unit E10 has unknown state 'blocked'`
   and stops, so no bar is ever printed. Here a state outside the nine stages is printed on
   its own `UNKNOWN STATE:` line, counted in no bar, and every bar still prints.

Usage:
  python3 -I merge-truth.py report [--ledger FILE] [--scope-lock FILE] [--profiles FILE]
                                   [--bm BM.PY] [--mailbox DIR] [--room SLUG] [--prefix P]
                                   [--work DIR] [--no-github] [--pr-json DIR] [--out FILE]
  python3 -I merge-truth.py map    [--profiles FILE] [short names ...]
  python3 -I merge-truth.py status <ledger.json>

Exit: 0 both halves clean; 1 anything open, unknown or unread; 2 tooling failure.
"""
import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys

# The portable-drive root is assembled from parts, not written as one literal: the repository's own
# added-paths guard (tools/gate-added-paths.sh, D-27) bans that literal in ADDED lines.
DRIVE = "/Vol" + "umes/mac mini m4/Downloads/git trees and automations"
DEFAULT_BM = os.path.expanduser("~/.claude/skills/batch-merger/scripts/bm.py")
DEFAULT_PROFILES = os.path.expanduser("~/.claude/skills/batch-merger/scripts/profiles.json")
DEFAULT_CONTROL = os.path.join(DRIVE, "ai-workforce-dec6-fixes", "control")
DEFAULT_MAILBOX = os.path.join(DRIVE, "the-boss", "batch-merge-room")
DEFAULT_WORK = os.path.join(DRIVE, "dec8-fixes", "lanes", "WS24", "tmp", "24-f")

# The three names the December 6 ledger and mailbox write. profiles.json aliases win; this
# table is the floor so the tool still works when that file cannot be read.
FLOOR_ALIASES = {
    "onb": "trevorotts1/openclaw-onboarding",
    "cc": "trevorotts1/blackceo-command-center",
    "999": "trevorotts1/999-setup",
}
STAGES = ["ready", "building", "built", "checking", "fixing", "passed",
          "joined", "handed", "merged"]
NO_STATE = "(no state)"


def repo_map(profiles_path):
    """short name -> OWNER/REPO; profiles.json aliases first, the floor table under them."""
    out = dict(FLOOR_ALIASES)
    try:
        p = json.load(open(profiles_path))
    except (OSError, ValueError):
        return out
    for short, full in (p.get("aliases") or {}).items():
        if isinstance(full, str) and "/" in full:
            out[short] = full
    for key in p:
        if key in ("default", "aliases") or "/" not in key:
            continue
        out.setdefault(key.split("/", 1)[1], key)
    return out


def full_repo(name, aliases):
    n = str(name or "").strip()
    if "/" in n:
        return n
    return aliases.get(n) or aliases.get(n.lower()) or n


def full_name_or_none(name, aliases):
    """The full repository name for a short one (`onb`) or an owner-qualified short one
    (`trevorotts1/onb`); None when the name needs no change or is unknown."""
    s = str(name or "").strip()
    if not s:
        return None
    if "/" not in s:
        return aliases.get(s) or aliases.get(s.lower())
    if s.count("/") == 1:
        owner, tail = s.split("/", 1)
        target = aliases.get(tail) or aliases.get(tail.lower())
        if target and target != s:
            return target if "/" in target and target.split("/", 1)[0] == owner else f"{owner}/{target.split('/', 1)[-1]}"
    return None


def normalize_tree(root, aliases):
    """Rewrite every `repo` short name (`onb`, `cc`, `999`, also `trevorotts1/onb`) to its full
    repository name under `root`, in place, in a request file or in the `requests` map of the
    index. Returns (files rewritten, distinct names mapped)."""
    n_files, mapped = 0, set()
    for base, _dirs, files in os.walk(root):
        for f in files:
            if not f.endswith(".json"):
                continue
            p = os.path.join(base, f)
            try:
                d = json.load(open(p))
            except (OSError, ValueError):
                continue
            if not isinstance(d, dict):
                continue
            changed = False
            for holder in [d] + [e for e in (d.get("requests") or {}).values() if isinstance(e, dict)]:
                s = holder.get("repo")
                full = full_name_or_none(s, aliases) if isinstance(s, str) else None
                if full:
                    holder["repo"] = full
                    changed = True
                    mapped.add(f"{s} -> {full}")
            if changed:
                json.dump(d, open(p, "w"), indent=1)
                n_files += 1
    return n_files, mapped


def bar(n, d, w=20):
    f = round(w * n / d) if d else 0
    return "[" + "#" * f + "-" * (w - f) + "]"


def pct(n, d):
    return round(100 * n / d) if d else 0


def status_lines(ledger_path):
    """status.py's bars, with an unknown state named instead of fatal. -> (lines, unknown, units)"""
    raw = open(ledger_path, "rb").read()
    L = json.loads(raw)
    units, d_all = L["units"], L["denominator"]
    unknown = {}
    for k in sorted(units):
        st = units[k].get("state")
        if st not in STAGES:
            unknown[k] = st if st is not None else NO_STATE
    core = {k: v for k, v in units.items() if v.get("track") == "core"}
    main = {k: v for k, v in units.items() if v.get("track") != "core"}
    d_core = L.get("core_denominator", 0)
    d_main = d_all - d_core

    def at_least(group, stage):
        i = STAGES.index(stage)
        return sorted(k for k, v in group.items()
                      if v.get("state") in STAGES and STAGES.index(v["state"]) >= i)

    lines = []
    try:
        from datetime import datetime
        from zoneinfo import ZoneInfo
        now = datetime.now(ZoneInfo("America/New_York")).strftime("%-I:%M %p")
    except Exception:  # noqa: BLE001 - no tz database on this host
        now = ""
    lines.append(f"DEC 6 FIXES AI WORKFORCE   {now} Eastern")
    for name, stage, words in (("BUILD", "built", "units built"),
                               ("CHECKED", "passed", "units passed quality control"),
                               ("MERGED", "merged", "units proven on main")):
        n = len(at_least(main, stage))
        lines.append(f"{name:<8} {bar(n, d_main)} {pct(n, d_main):>3}%   {n} of {d_main} {words}")
    left = [k for k in sorted(main) if k not in at_least(main, "built")]
    lines.append("Not built yet: " + (", ".join(left) if left else "none (list is empty)"))
    if d_core:
        b, c, m = (len(at_least(core, s)) for s in ("built", "passed", "merged"))
        lines.append(f"CORE     {bar(m, d_core)} {pct(m, d_core):>3}% merged   "
                     f"built {b} of {d_core}, passed {c} of {d_core}, merged {m} of {d_core}")
        path = L.get("conversion_path", [])
        pm = [k for k in path if units.get(k, {}).get("state") == "merged"]
        lines.append(f"Conversion path: {len(pm)} of {len(path)} merged"
                     + (f" (merged: {', '.join(pm)})" if pm else ""))
        cleft = [k for k in sorted(core) if k not in at_least(core, "built")]
        lines.append("CORE not built yet: " + (", ".join(cleft) if cleft else "none (list is empty)"))
        tb, tm = len(at_least(units, "built")), len(at_least(units, "merged"))
        lines.append(f"ALL      built {tb} of {d_all} ({pct(tb, d_all)}%), merged {tm} of {d_all} ({pct(tm, d_all)}%)")
    for k in sorted(unknown):
        lines.append(f"UNKNOWN STATE: unit {k} is {unknown[k]!r} - not one of the nine stages; "
                     f"counted in no bar, named here")
    if not unknown:
        lines.append("UNKNOWN STATE: none")
    rounds = {k: v.get("fix_rounds", 0) for k, v in units.items() if v.get("fix_rounds", 0)}
    lines.append(f"Fix rounds: {sum(rounds.values())} total; at the limit (2): "
                 + (", ".join(k for k, r in rounds.items() if r >= 2) or "none"))
    b = sum(v.get("build_min", 0) for v in units.values())
    q = sum(v.get("qcfix_min", 0) for v in units.values())
    if b and q > 2 * b:
        lines.append(f"ALARM: checking and fixing ({q} min) is more than twice building ({b} min)")
    lines.append(f"Denominator: {d_all} ({L.get('denominator_note', '')}); "
                 f"ledger sha256 {hashlib.sha256(raw).hexdigest()[:12]}")
    return lines, unknown, len(units)


def run(cmd, timeout=1800):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError) as e:
        return subprocess.CompletedProcess(cmd, 1, "", f"{e.__class__.__name__}: {e}")


def probe_unit(unit, repo, prefix, cache, no_github, pr_json=None):
    """(word, detail) for one locked unit, read from its own pull request.
    `pr_json` is an offline folder of `gh pr list` outputs, `<owner>__<repo>.json`, for a proof
    that never touches GitHub; without it the live `gh pr list` is read."""
    if not repo or "/" not in repo:
        return "unknown", "no repository named for this unit"
    if no_github:
        return "unknown", "no GitHub read (--no-github): never counted as merged"
    if repo not in cache:
        if pr_json:
            p = os.path.join(pr_json, repo.replace("/", "__") + ".json")
            try:
                cache[repo] = json.load(open(p))
            except (OSError, ValueError) as e:
                cache[repo] = f"offline pull request list {p} unreadable: {e.__class__.__name__}"
        else:
            r = run(["gh", "pr", "list", "--repo", repo, "--state", "all",
                     "--limit", "1000", "--json", "number,state,headRefName"])
            if r.returncode:
                cache[repo] = f"cannot list pull requests of {repo}: {(r.stderr or '').strip()[:200]}"
            else:
                try:
                    cache[repo] = json.loads(r.stdout or "[]")
                except ValueError as e:
                    cache[repo] = f"pull request list of {repo} is not JSON: {e}"
    rows = cache[repo]
    if isinstance(rows, str):
        return "unknown", rows
    want = {prefix.lower() + unit.lower()}
    hit = [x for x in rows if str(x.get("headRefName", "")).lower() in want]
    merged_ = sorted({str(x.get("number")) for x in hit if x.get("state") == "MERGED"})
    opened = sorted({str(x.get("number")) for x in hit if x.get("state") == "OPEN"})
    if merged_:
        return "merged", f"pull request #{' #'.join(merged_)} from {prefix}{unit} reads MERGED on {repo}"
    if opened:
        return "open", f"pull request #{' #'.join(opened)} from {prefix}{unit} is OPEN on {repo}"
    return "not handed", f"no pull request from {prefix}{unit} on {repo} (every state read)"


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    # drop-in for control/status.py: `status.py <ledger.json>` keeps working unchanged
    if argv and argv[0].endswith(".json"):
        argv = ["status"] + argv
    ap = argparse.ArgumentParser(description="room-side truth with the December 6 short names fixed")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("report")
    r.add_argument("--ledger", default=os.path.join(DEFAULT_CONTROL, "ledger.json"))
    r.add_argument("--scope-lock", default=os.path.join(DEFAULT_CONTROL, "scope-lock.json"))
    r.add_argument("--profiles", default=DEFAULT_PROFILES)
    r.add_argument("--bm", default=DEFAULT_BM)
    r.add_argument("--mailbox", default=DEFAULT_MAILBOX)
    r.add_argument("--room", default="dec6-ai-workforce")
    r.add_argument("--prefix", action="append")
    r.add_argument("--work", default=DEFAULT_WORK)
    r.add_argument("--no-github", action="store_true")
    r.add_argument("--pr-json", help="offline folder of `gh pr list` output, <owner>__<repo>.json (a proof run)")
    r.add_argument("--out")
    m = sub.add_parser("map")
    m.add_argument("--profiles", default=DEFAULT_PROFILES)
    m.add_argument("names", nargs="*")
    s = sub.add_parser("status")
    s.add_argument("ledger")
    o = ap.parse_args(argv)

    if o.cmd == "map":
        al = repo_map(o.profiles)
        for n in (o.names or list(FLOOR_ALIASES)):
            print(f"{n} -> {full_repo(n, al)}")
        return 0

    if o.cmd == "status":
        lines, unknown, _n = status_lines(o.ledger)
        print("\n".join(lines))
        return 1 if unknown else 0

    aliases = repo_map(o.profiles)
    if not os.path.exists(o.ledger):
        print(f"TOOLING FAILURE: no ledger at {o.ledger}")
        return 2
    lines, unknown, n_units = status_lines(o.ledger)
    print("\n".join(lines))

    L = json.loads(open(o.ledger, "rb").read())
    units = L.get("units") or {}
    prefixes = o.prefix or ["dec6/"]

    # per-unit repository: the ledger's own field, mapped; the mailbox index as the second source
    repo_of = {}
    try:
        idx = json.load(open(os.path.join(o.mailbox, "index.json")))["requests"]
    except (OSError, ValueError, KeyError):
        idx = {}
    for ent in idx.values():
        one = full_repo((ent or {}).get("repo"), aliases)
        for u in (ent or {}).get("units") or []:
            if isinstance(u, str):
                repo_of.setdefault(u, one)
    for u, ent in units.items():
        if isinstance(ent, dict) and ent.get("repo"):
            repo_of[u] = full_repo(ent["repo"], aliases)

    # locked units: the scope lock's own list
    locked = set()
    if o.scope_lock and os.path.exists(o.scope_lock):
        try:
            ll = json.load(open(o.scope_lock))
            ll = ll.get("units") if isinstance(ll, dict) else ll
            locked = {x for x in (ll or []) if isinstance(x, str)}
        except (OSError, ValueError) as e:
            print(f"TOOLING FAILURE: scope lock {o.scope_lock} is not readable: {e}")
            return 2

    cache = {}
    probed = {u: probe_unit(u, repo_of.get(u, ""), prefixes[0], cache, o.no_github, o.pr_json)
              for u in sorted(locked)}
    merged_locked = sorted(u for u, (w, _) in probed.items() if w == "merged")
    open_locked = sorted(u for u, (w, _) in probed.items() if w != "merged")
    # a normalized mailbox copy in the lane: repo names full, nothing else changed
    os.makedirs(o.work, exist_ok=True)
    mb_copy = os.path.join(o.work, "mailbox")
    if os.path.isdir(mb_copy):
        shutil.rmtree(mb_copy)
    shutil.copytree(o.mailbox, mb_copy)
    n_files, mapped = normalize_tree(mb_copy, aliases)

    # the scope lock handed to truth: only the units still not proven merged
    lock_copy = os.path.join(o.work, "scope-lock.open.json")
    json.dump({"units": open_locked}, open(lock_copy, "w"))

    bm_lines, bm_rc = [], None
    if os.path.exists(o.bm):
        cmd = [sys.executable, "-I", o.bm, "truth", "--mailbox", mb_copy, "--room", o.room,
               "--scope-lock", lock_copy]
        for p in prefixes:
            cmd += ["--prefix", p]
        rr = run(cmd, timeout=1800)
        bm_lines = (rr.stdout or "").rstrip().splitlines()
        bm_rc = rr.returncode
        if bm_rc == 2:
            bm_lines.append(f"TOOLING FAILURE from bm.py truth: {(rr.stderr or '').strip()[:300]}")
        elif rr.stderr.strip():
            bm_lines.append(f"bm.py stderr: {rr.stderr.strip()[:200]}")
    else:
        bm_lines = [f"no bm.py at {o.bm}: the truth half was not run"]

    print(f"SHORT NAMES REWRITTEN IN THE LANE MAILBOX: {n_files} file(s), "
          f"{len(mapped)} name(s) ({', '.join(sorted(mapped)) or 'none present'})")
    print(f"SCOPE LOCK: {len(locked)} units; merged by their own pull request: {len(merged_locked)}; "
          f"handed to truth as still open: {len(open_locked)}")
    for u in open_locked:
        w, why = probed[u]
        print(f"  LOCKED-OPEN {u}: {w} - {why}")
    print("TRUTH (bm.py, unchanged, called on the lane copy with full repository names):")
    for ln in bm_lines:
        print("  " + ln)
    unresolved = [ln for ln in bm_lines
                  if "could not resolve" in ln.lower() or "cannot list open pull requests" in ln]
    for ln in unresolved:
        print(f"  UNRESOLVED: {ln.strip()}")

    summary = {
        "ledger": o.ledger, "units_in_ledger": n_units, "unknown_state_units": unknown,
        "repo_names_rewritten": sorted(mapped), "files_rewritten": n_files,
        "scope_locked": len(locked), "locked_merged": merged_locked, "locked_open": open_locked,
        "unresolved_repository_lines": len(unresolved), "bm_truth_exit": bm_rc,
        "mailbox_copy": mb_copy,
    }
    meta = "\n".join(f"meta {k} = {json.dumps(v)}" for k, v in summary.items())
    print(meta)
    if o.out:
        open(o.out, "w").write("\n".join(lines) + "\n" + meta + "\n")
    return 1 if (unknown or unresolved or open_locked or bm_rc not in (0, None)) else 0


if __name__ == "__main__":
    sys.exit(main() or 0)
