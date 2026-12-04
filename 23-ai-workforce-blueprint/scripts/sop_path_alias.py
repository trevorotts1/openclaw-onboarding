#!/usr/bin/env python3
"""Legacy SOP path resolver for the department-group physical move.

The SOP *keys* never change. What changes is where a file physically lives:
release-one kept every file at its original path; the department move relocates
it to
    <skill>/department-groups/<department>/<original-top-level>/<rest>

Every department that moves files writes a MOVE-MAP.json next to its catalog:

    department-groups/<department>/MOVE-MAP.json
    { "aliases": { "<old repo-relative path>": "<new repo-relative path>" }, ... }

This module is the one loader for that contract. A legacy consumer keeps using
the old path and calls resolve_path(old); it gets the new path, or the input
unchanged when no move applies (so a mixed pre/post-move tree still works).

Pure standard library. Never edits a file.

    python3 sop_path_alias.py --check <repo-root>
        exit 0 when every alias target exists, 1 on any dangling target.
"""
import json
import os
import sys


def skill_dir_from(repo_root):
    """The 23-ai-workforce-blueprint directory inside a repository root."""
    return os.path.join(repo_root, "23-ai-workforce-blueprint")


def load_alias_map(skill_dir):
    """Return {old_path: new_path} merged from every department MOVE-MAP.json.

    Paths are repository-relative (the form used by SOP-MAP.csv and by
    sop_inventory records), so callers never need to know the skill-dir offset.
    """
    aliases = {}
    dg = os.path.join(skill_dir, "department-groups")
    if not os.path.isdir(dg):
        return aliases
    for name in sorted(os.listdir(dg)):
        mm = os.path.join(dg, name, "MOVE-MAP.json")
        if not os.path.isfile(mm):
            continue
        with open(mm, encoding="utf-8") as fh:
            doc = json.load(fh)
        for old, new in (doc.get("aliases") or {}).items():
            aliases[old] = new
    return aliases


def resolve_path(path, aliases=None, skill_dir=None):
    """Resolve one legacy repo-relative path through the alias table."""
    if aliases is None:
        if skill_dir is None:
            raise ValueError("resolve_path needs aliases or skill_dir")
        aliases = load_alias_map(skill_dir)
    return aliases.get(path, path)


def _check(repo_root):
    skill = skill_dir_from(repo_root)
    aliases = load_alias_map(skill)
    dangling = []
    for old, new in sorted(aliases.items()):
        # Aliases are repo-relative; the destination is under <repo>/23-...
        target = os.path.join(repo_root, new) if new.startswith("23-ai-workforce-blueprint/") \
            else os.path.join(skill, new)
        if not os.path.isfile(target):
            dangling.append((old, new))
    print("sop_path_alias: aliases=%d dangling=%d" % (len(aliases), len(dangling)))
    for old, new in dangling[:20]:
        print("DANGLING %s -> %s" % (old, new))
    return 0 if aliases and not dangling else (1 if dangling else 0)


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--check":
        sys.exit(_check(sys.argv[2]))
    print("usage: sop_path_alias.py --check <repo-root>", file=sys.stderr)
    sys.exit(2)
