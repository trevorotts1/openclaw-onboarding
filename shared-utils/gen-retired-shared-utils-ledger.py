#!/usr/bin/env python3
"""
gen-retired-shared-utils-ledger.py — build shared-utils/_retired-shared-utils.json,
the provenance ALLOWLIST reconcile-orphan-shared-utils.py needs before it may
quarantine anything on a box.

WHY (DEC9 N6 / WS20-c). shared-utils/ is delivered by an ADDITIVE merge-copy, so
a helper canonical DELETED stays on every box forever. The reconciler used to
treat "no source counterpart" as an orphan, which is a BLACKLIST rule: a
box-local file also has no source counterpart, and that rule would eat it.
This ledger is the ALLOWLIST. Per retired path it records every content sha
(sha256 of the file's bytes) that path carried in canonical history, across all
refs, so a box many versions behind is matched as precisely as a current one.

reconcile-orphan-shared-utils.py may quarantine a box file only when BOTH keys
match: its path RELATIVE TO the shared-utils tree is in this ledger AND its
bytes hash to one the ledger records. A box-local file fails the path key. A
client-EDITED dead file fails the sha key and is reported as a CONFLICT and
left, never moved.

Run: python3 shared-utils/gen-retired-shared-utils-ledger.py [--repo DIR] [--out FILE]
The ledger is committed; regenerate after canonical retires another file.
"""
import argparse
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

TOOL = "gen-retired-shared-utils-ledger.py"
SCHEMA = "openclaw/retired-shared-utils@1"
PREFIX = "shared-utils/"


def git(repo, *args):
    r = subprocess.run(["git", "-C", str(repo), *args],
                       capture_output=True, text=True)
    if r.returncode != 0:
        raise SystemExit(f"FATAL: git {' '.join(args)} failed: {r.stderr.strip()}")
    return r.stdout


def paths_at(repo, rev):
    out = git(repo, "ls-tree", "-r", "--name-only", rev, "--", PREFIX)
    return {ln.removesuffix("") for ln in out.splitlines() if ln}


def deleted_paths(repo):
    out = git(repo, "log", "--all", "--full-history", "--diff-filter=D",
              "--name-status", "--format=", "--", PREFIX)
    return {ln.split("\t", 1)[1] for ln in out.splitlines()
            if ln.startswith("D\t") and "\t" in ln}


def content_shas(repo, path):
    shas = set()
    commits = git(repo, "rev-list", "--all", "--full-history", "--", path).split()
    for c in commits:
        tree = git(repo, "ls-tree", c, "--", path).strip()
        m = re.match(r"^\d+ blob ([0-9a-f]+)\t", tree)
        if not m:
            continue
        blob = git(repo, "cat-file", "-p", m.group(1))
        shas.add(hashlib.sha256(blob.encode("utf-8", "surrogateescape")).hexdigest())
    return sorted(shas)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.strip().splitlines()[0])
    ap.add_argument("--repo", default=str(Path(__file__).resolve().parent.parent))
    ap.add_argument("--out", default=str(Path(__file__).resolve().parent
                                         / "_retired-shared-utils.json"))
    args = ap.parse_args(argv)

    repo = Path(args.repo)
    head = git(repo, "rev-parse", "HEAD").strip()
    at_head = paths_at(repo, "HEAD")
    retired = {}
    for path in sorted(deleted_paths(repo)):
        if path in at_head:
            continue  # deleted on an old branch but shipped at HEAD: not retired
        shas = content_shas(repo, path)
        if not shas:
            print(f"WARN: {path} has no history blob; left out", file=sys.stderr)
            continue
        retired[path[len(PREFIX):]] = shas

    ledger = {
        "schema": SCHEMA,
        "tool": TOOL,
        "generated_from": head,
        "note": ("Paths under shared-utils/ that canonical once shipped and no "
                 "longer does, with every content sha each path carried. "
                 "reconcile-orphan-shared-utils.py quarantines only a file whose "
                 "relative path AND bytes both match."),
        "retired": retired,
    }
    Path(args.out).write_text(json.dumps(ledger, indent=2, sort_keys=True) + "\n",
                              encoding="utf-8")
    print(f"RETIRED-LEDGER paths={len(retired)} shas={sum(len(v) for v in retired.values())} "
          f"out={args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
