#!/usr/bin/env python3
"""sop_move_alias.py — resolve an old SOP path to its moved department home.

The physical SOP move (SUP-1796395796) relocated SOP files under
``23-ai-workforce-blueprint/department-groups/<dept>/<original-repo-relative-path>``
and left a symlink at each old path plus a ``MOVE-MAP.json`` alias table in the
department home. This shim is the machine-readable face of that alias layer for
readers that resolve paths without following symlinks.

    python3 sop_move_alias.py --path 23-ai-workforce-blueprint/templates/role-library/billing/chief-financial-officer.md
    python3 sop_move_alias.py --check        # every old path resolves, every new file exists

Python 3 stdlib only. Read-only; never edits the repo.
"""
import argparse
import glob
import json
import os
import sys

_SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_REPO_ROOT = os.path.dirname(_SKILL_DIR)
_GROUPS_DIR = os.path.join(_SKILL_DIR, "department-groups")


def load_alias_map(groups_dir=_GROUPS_DIR):
    """Merge every department-groups/*/MOVE-MAP.json into {old: new} (repo-relative)."""
    merged = {}
    for mj in sorted(glob.glob(os.path.join(groups_dir, "*", "MOVE-MAP.json"))):
        try:
            with open(mj, encoding="utf-8") as fh:
                doc = json.load(fh)
        except (OSError, ValueError):
            continue
        for old, new in (doc.get("map") or {}).items():
            merged[old] = new
    return merged


def resolve(path, alias_map=None):
    """Return the new repo-relative path for an old one, else the input unchanged."""
    if alias_map is None:
        alias_map = load_alias_map()
    return alias_map.get(path, path)


def check(alias_map=None, repo_root=_REPO_ROOT):
    """Return list of problems; empty means every alias resolves and target exists."""
    if alias_map is None:
        alias_map = load_alias_map()
    problems = []
    for old, new in sorted(alias_map.items()):
        new_abs = os.path.join(repo_root, new)
        if not os.path.isfile(new_abs):
            problems.append("NEW-MISSING %s -> %s" % (old, new))
        old_abs = os.path.join(repo_root, old)
        if not os.path.exists(old_abs):
            problems.append("OLD-UNRESOLVED %s" % old)
    return problems


def main(argv=None):
    ap = argparse.ArgumentParser(description="Resolve old SOP paths to moved department homes.")
    ap.add_argument("--path", help="old repo-relative path to resolve")
    ap.add_argument("--check", action="store_true", help="verify every alias resolves")
    args = ap.parse_args(argv)
    amap = load_alias_map()
    if args.check:
        probs = check(amap)
        print("sop_move_alias: aliases=%d problems=%d" % (len(amap), len(probs)))
        for p in probs:
            print("PROBLEM " + p)
        return 1 if probs else 0
    if args.path:
        print(resolve(args.path, amap))
        return 0
    ap.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
