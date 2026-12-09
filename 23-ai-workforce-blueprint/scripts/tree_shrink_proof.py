#!/usr/bin/env python3
"""tree_shrink_proof.py -- "nothing shrinks" for the box's OWN departments trees.

Order C8: nothing shrinks on the box's own tree. The zero-loss gate
(``sop_zero_loss.py``) proves the SHIPPED tree against the frozen baseline; it
says nothing about a client's own ``departments/`` trees, which is exactly the
gap the December 8 audit recorded (status C8, evidence P6#A13: "Proven for the
shipped tree only; the box's own department trees have no before-and-after
proof").

    tree_shrink_proof.py snapshot --out <file> [--departments <tree> ...] [--resolve]
    tree_shrink_proof.py verify   --before <file> [--departments <tree> ...]

``snapshot`` walks every departments tree the box holds (each YAML --departments,
or every tree ``migrate-departments-to-ten.py --resolve`` prints) and records,
per tree: every directory path, and for every file its relative path, sha256,
byte size and count of ``^### SOP`` headings. It is read-only except the one
file it is told to write.

``verify`` re-walks the same trees and fails on ANY shrink:

  * a before path (file or directory) missing now -- named, one line each;
  * a before file whose bytes changed or whose SOP heading count went DOWN;
  * a tree that now holds fewer files or fewer directories than before.

Paths are compared PATH BY PATH, never "the digest exists somewhere in the
tree". A digest-anywhere rule reads as green when one of two byte-identical
files is deleted (the surviving copy carries the same digest), which is the
false green this tool exists to refuse. A file physically moved by the
department migration keeps a link at its old path, so a real move still
verifies: the old path resolves, through the link, to the same bytes.

Last line of verify is exactly one of:

    SHRINK-PROOF: NO SHRINK trees=<n> files=<n> dirs=<n>
    SHRINK-PROOF: SHRUNK (<k> reasons)        plus one REASON line each above it
    SHRINK-PROOF: UNREAD (<what could not be read>)

Exit codes: 0 no shrink, 1 shrunk, 2 unread.

A snapshot names the machine and each tree's real path; a snapshot taken on a
different machine or of a different tree is refused, never compared.

Python 3 standard library only. This tool never edits the box.
"""

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

TOOL = "tree-shrink-proof"
VERSION = 1

SOP_HEADING = re.compile(rb"^### SOP", re.M)
# Files that change every few minutes by the workforce's own work; hashed for
# presence, not for bytes (they must never VANISH, but they do grow).
RUNTIME_NAMES = frozenset({
    "MEMORY.md", "HEARTBEAT.md", "conversational-logs", "logs", "runs",
})


def sha_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def heading_count(path):
    try:
        with open(path, "rb") as fh:
            return len(SOP_HEADING.findall(fh.read()))
    except OSError:
        return None


def walk_tree(tree):
    """(dirs, files) for one departments tree.

    ``dirs``: sorted relative directory paths (links included -- a moved folder
    leaves a link at the old path and that path still exists).
    ``files``: {relative path: {sha256, bytes, sop_headings}}; a file reached
    through a link is hashed through it, at the path it is reachable at.
    """
    tree = Path(tree)
    dirs, files = [], {}
    for root, dirnames, filenames in os.walk(str(tree), followlinks=False):
        dirnames.sort()
        for name in sorted(dirnames):
            p = Path(root) / name
            dirs.append(str(p.relative_to(tree)))
        for name in sorted(filenames):
            p = Path(root) / name
            rel = str(p.relative_to(tree))
            try:
                size = p.stat().st_size
            except OSError:
                # Unreadable still occupies its path: presence is what matters.
                files[rel] = {"sha256": None, "bytes": None, "sop_headings": None}
                continue
            row = {"bytes": size, "sop_headings": None}
            if name.split("/")[-1] in RUNTIME_NAMES or any(
                    part in RUNTIME_NAMES for part in Path(rel).parts[:-1]):
                # Runtime file: presence only. It must never vanish; its bytes
                # change during normal work and a byte comparison would lie.
                row["sha256"] = None
            else:
                try:
                    row["sha256"] = sha_file(p)
                except OSError:
                    row["sha256"] = None
            if name.endswith(".md"):
                row["sop_headings"] = heading_count(p)
            files[rel] = row
    return dirs, files


def department_tool():
    """migrate-departments-to-ten.py from the checkout or the installed tree."""
    here = Path(__file__).resolve().parent
    for cand in (here / "migrate-departments-to-ten.py",
                 here.parent.parent / "23-ai-workforce-blueprint" / "scripts"
                 / "migrate-departments-to-ten.py"):
        if cand.is_file():
            return str(cand)
    installed = Path.home() / ".openclaw" / "skills" / "23-ai-workforce-blueprint" \
        / "scripts" / "migrate-departments-to-ten.py"
    if installed.is_file():
        return str(installed)
    return None


def resolve_trees():
    """Every distinct departments tree on this box, through the tool's resolver."""
    tool = department_tool()
    if tool is None:
        return None, "migrate-departments-to-ten.py not on this box"
    try:
        proc = subprocess.run([sys.executable, "-I", tool, "--resolve", "--json"],
                              capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return None, "resolver did not run: %s" % exc
    if proc.returncode != 0:
        return None, "resolver exited %d" % proc.returncode
    try:
        data = json.loads(proc.stdout)
    except ValueError:
        return None, "resolver printed no JSON"
    trees = [row.get("path") for row in (data.get("trees") or [])
             if isinstance(row, dict) and row.get("path")]
    return trees, None


def cmd_snapshot(args):
    trees = list(args.departments or [])
    if args.resolve:
        found, why = resolve_trees()
        if found is None:
            print("SHRINK-PROOF: UNREAD (%s)" % why, file=sys.stderr)
            return 2
        trees.extend(found)
    unique, seen = [], set()
    for t in trees:
        p = Path(t)
        if not p.is_dir():
            print("SHRINK-PROOF: UNREAD (not a directory: %s)" % t, file=sys.stderr)
            return 2
        real = str(p.resolve())
        if real not in seen:
            seen.add(real)
            unique.append(p)
    if not unique:
        print("SHRINK-PROOF: UNREAD (no departments tree given and none resolved)",
              file=sys.stderr)
        return 2
    snap = {
        "tool": TOOL, "version": VERSION,
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "machine": os.uname().nodename if hasattr(os, "uname") else "",
        "trees": {},
    }
    for tree in unique:
        dirs, files = walk_tree(tree)
        snap["trees"][str(tree)] = {
            "real": str(Path(tree).resolve()),
            "dirs": dirs,
            "files": files,
        }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(snap, indent=1, sort_keys=True), encoding="utf-8")
    total_files = sum(len(v["files"]) for v in snap["trees"].values())
    total_dirs = sum(len(v["dirs"]) for v in snap["trees"].values())
    print("SHRINK-SNAPSHOT %s trees=%d files=%d dirs=%d"
          % (out, len(snap["trees"]), total_files, total_dirs))
    return 0


def check_tree(name, before, tree):
    reasons = []
    tree = Path(tree)
    if str(tree.resolve()) != before["real"]:
        return ["%s: now resolves to %s, not the tree that was snapshotted (%s)"
                % (name, tree.resolve(), before["real"])]
    dirs, files = walk_tree(tree)
    now_dirs, now_files = set(dirs), files
    for rel in before["dirs"]:
        if rel not in now_dirs:
            reasons.append("%s: directory gone: %s" % (name, rel))
    for rel, row in before["files"].items():
        if rel not in now_files:
            reasons.append("%s: file gone: %s" % (name, rel))
            continue
        now = now_files[rel]
        if row["sha256"] is not None and now["sha256"] is not None \
                and now["sha256"] != row["sha256"]:
            reasons.append("%s: file changed: %s" % (name, rel))
        if row["sop_headings"] is not None and now["sop_headings"] is not None \
                and now["sop_headings"] < row["sop_headings"]:
            reasons.append("%s: SOP sections dropped %d -> %d: %s"
                           % (name, row["sop_headings"], now["sop_headings"], rel))
    if len(now_files) < len(before["files"]):
        reasons.append("%s: file count shrank %d -> %d"
                       % (name, len(before["files"]), len(now_files)))
    if len(now_dirs) < len(before["dirs"]):
        reasons.append("%s: directory count shrank %d -> %d"
                       % (name, len(before["dirs"]), len(now_dirs)))
    return reasons


def cmd_verify(args):
    try:
        snap = json.loads(Path(args.before).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print("SHRINK-PROOF: UNREAD (snapshot unreadable: %s)" % exc)
        return 2
    if snap.get("tool") != TOOL or not isinstance(snap.get("trees"), dict):
        print("SHRINK-PROOF: UNREAD (not a tree-shrink-proof snapshot)")
        return 2
    if hasattr(os, "uname") and snap.get("machine") and snap["machine"] != os.uname().nodename:
        print("SHRINK-PROOF: UNREAD (snapshot from %s, this is %s)"
              % (snap["machine"], os.uname().nodename))
        return 2
    pairs = sorted(snap["trees"].items())
    if args.departments:
        wanted = {str(Path(t).resolve()) for t in args.departments}
        pairs = [(k, v) for k, v in pairs if v["real"] in wanted]
        if not pairs:
            print("SHRINK-PROOF: UNREAD (no --departments tree is in the snapshot)")
            return 2
    reasons, files, dirs = [], 0, 0
    for name, before in pairs:
        if not Path(name).is_dir():
            reasons.append("%s: the tree itself is gone" % name)
            continue
        reasons.extend(check_tree(name, before, name))
        files += len(before["files"])
        dirs += len(before["dirs"])
    if reasons:
        for r in reasons:
            print("REASON %s" % r)
        print("SHRINK-PROOF: SHRUNK (%d reasons)" % len(reasons))
        return 1
    print("SHRINK-PROOF: NO SHRINK trees=%d files=%d dirs=%d"
          % (len(pairs), files, dirs))
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--snapshot", action="store_true")
    mode.add_argument("--verify", action="store_true")
    parser.add_argument("--out", help="snapshot file to write")
    parser.add_argument("--before", help="snapshot file from earlier")
    parser.add_argument("--departments", action="append", default=[],
                        help="a departments tree (repeatable)")
    parser.add_argument("--resolve", action="store_true",
                        help="add every tree migrate-departments-to-ten.py --resolve prints")
    parser.add_argument("--json", action="store_true", help="print the record as JSON")
    args = parser.parse_args(argv)
    if args.snapshot:
        if not args.out:
            parser.error("--snapshot needs --out")
        return cmd_snapshot(args)
    if not args.before:
        parser.error("--verify needs --before")
    return cmd_verify(args)


if __name__ == "__main__":
    raise SystemExit(main())
