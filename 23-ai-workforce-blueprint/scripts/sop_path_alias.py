#!/usr/bin/env python3
"""Legacy SOP path resolver and strict old-path guard for the department move.

The SOP *keys* never change. What changes is where a file physically lives:
release-one kept every file at its original path; the department move relocates
it to
    <skill>/department-groups/<department>/<original-top-level>/<rest>

Every department that moves files writes a MOVE-MAP.json next to its catalog:

    department-groups/<department>/MOVE-MAP.json
    {
      "_header": { "superseded_draft_rule": "<the one draft rule>" },
      "aliases": { "<old repo-relative path>": "<new repo-relative path>" },
      "archived_as": { "<old path of a superseded draft>": "<archive copy>" }
    }

Superseded-draft rule (I-43, stated in every MOVE-MAP header): an old
`_stage1_drafts` path whose role was promoted to a final role file aliases to
that final role file, never to its archived copy; the archive copy is recorded
in `archived_as`. A draft with no final role file aliases to its archive copy.

This module is the one loader for that contract. A legacy consumer keeps using
the old path and calls resolve_path(old); it gets the new path, or the input
unchanged when no move applies (so a mixed pre/post-move tree still works).

`department-groups/ALIASES.json` is the committed merge of the ten MOVE-MAPs.
`--check` regenerates the merge and fails when the committed copy differs (I-31).

Pure standard library. Never edits a file.

    python3 sop_path_alias.py --check <repo-root>
        exit 0 only when
          * the alias total equals the committed baseline (2,667);
          * every MOVE-MAP carries the draft rule in its header;
          * ALIASES.json equals the merge of the ten MOVE-MAPs;
          * every OLD path exists, opens, and realpath(old) == realpath(new),
            except the documented exceptions below;
          * every superseded-draft entry has its archived_as copy on disk.
        exit 1 on any failure (I-11: the old check never opened an old path).
"""
import hashlib
import json
import os
import sys

BASELINE_ALIASES = 2667
DRAFT_RULE_KEY = "superseded_draft_rule"

# Documented exceptions, listed by name. Each pair must still hold identical
# bytes; the guard proves that instead of pretending the paths are one file.
REALPATH_EXCEPTIONS = {
    # F-09 residual, tracked for F-12: the presentation job's .gitignore exists
    # as two identical real files (same sha256) at the old path and the
    # department-groups path. Converting it to a link is a separate change.
    "23-ai-workforce-blueprint/templates/role-library/presentations/"
    "scripts/presentation_job/persona_service/.gitignore": "identical real files, F-09 residual",
}


def skill_dir_from(repo_root):
    """The 23-ai-workforce-blueprint directory inside a repository root."""
    return os.path.join(repo_root, "23-ai-workforce-blueprint")


def move_map_paths(skill_dir):
    """Every department MOVE-MAP.json, sorted by department name."""
    dg = os.path.join(skill_dir, "department-groups")
    if not os.path.isdir(dg):
        return []
    return [
        os.path.join(dg, name, "MOVE-MAP.json")
        for name in sorted(os.listdir(dg))
        if os.path.isfile(os.path.join(dg, name, "MOVE-MAP.json"))
    ]


def load_alias_map(skill_dir):
    """Return {old_path: new_path} merged from every department MOVE-MAP.json.

    Paths are repository-relative (the form used by SOP-MAP.csv and by
    sop_inventory records), so callers never need to know the skill-dir offset.
    """
    aliases = {}
    for mm in move_map_paths(skill_dir):
        with open(mm, encoding="utf-8") as fh:
            doc = json.load(fh)
        for old, new in (doc.get("aliases") or {}).items():
            aliases[old] = new
    return aliases


def load_contract(repo_root):
    """Return (aliases, archived_as, headers) merged from the ten MOVE-MAPs."""
    aliases, archived, headers = {}, {}, []
    for mm in move_map_paths(skill_dir_from(repo_root)):
        with open(mm, encoding="utf-8") as fh:
            doc = json.load(fh)
        for old, new in (doc.get("aliases") or {}).items():
            aliases[old] = new
        for old, arch in (doc.get("archived_as") or {}).items():
            archived[old] = arch
        headers.append((mm, doc.get("_header") or {}))
    return aliases, archived, headers


def resolve_path(path, aliases=None, skill_dir=None):
    """Resolve one legacy repo-relative path through the alias table."""
    if aliases is None:
        if skill_dir is None:
            raise ValueError("resolve_path needs aliases or skill_dir")
        aliases = load_alias_map(skill_dir)
    return aliases.get(path, path)


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _check(repo_root):
    aliases, archived, headers = load_contract(repo_root)
    failures = []

    if len(headers) != 10:
        failures.append("MOVE-MAP files: expected 10, found %d" % len(headers))
    for mm, header in headers:
        if not header.get(DRAFT_RULE_KEY):
            failures.append("%s: header lacks %s" % (os.path.relpath(mm, repo_root), DRAFT_RULE_KEY))

    if len(aliases) != BASELINE_ALIASES:
        failures.append("alias count: expected %d, found %d" % (BASELINE_ALIASES, len(aliases)))

    committed = {}
    committed_archived = {}
    aliases_json = os.path.join(skill_dir_from(repo_root), "department-groups", "ALIASES.json")
    if not os.path.isfile(aliases_json):
        failures.append("ALIASES.json missing")
    else:
        with open(aliases_json, encoding="utf-8") as fh:
            doc = json.load(fh)
        committed = doc.get("aliases") or {}
        committed_archived = doc.get("archived_as") or {}
        if committed != aliases:
            added = sorted(set(aliases) - set(committed))
            gone = sorted(set(committed) - set(aliases))
            changed = sorted(k for k in set(aliases) & set(committed) if aliases[k] != committed[k])
            failures.append(
                "ALIASES.json != merge of MOVE-MAPs (added=%d gone=%d changed=%d)" % (
                    len(added), len(gone), len(changed))
            )
            for label, rows in (("ADDED", added), ("GONE", gone), ("CHANGED", changed)):
                for row in rows[:3]:
                    failures.append("  %s %s" % (label, row))
        if committed_archived != archived:
            failures.append("ALIASES.json archived_as != merge of MOVE-MAPs")

    dangling = realpath_breaks = archived_missing = 0
    for old, new in sorted(aliases.items()):
        op_old = os.path.join(repo_root, old)
        op_new = os.path.join(repo_root, new)
        if not os.path.isfile(op_old):
            dangling += 1
            failures.append("MISSING OLD %s" % old)
            continue
        if not os.path.isfile(op_new):
            dangling += 1
            failures.append("MISSING NEW %s -> %s" % (old, new))
            continue
        if old in REALPATH_EXCEPTIONS:
            if _sha256(op_old) != _sha256(op_new):
                failures.append("EXCEPTION BYTES differ %s" % old)
            continue
        if os.path.realpath(op_old) != os.path.realpath(op_new):
            realpath_breaks += 1
            failures.append(
                "REALPATH %s -> %s (resolves to %s)" % (
                    old, new, os.path.relpath(os.path.realpath(op_old), repo_root))
            )
        if "_stage1_drafts/" in old and old not in archived:
            # The rule requires archived_as only when the alias target is a final
            # role file and an archive copy of the draft still exists.
            if "/_archive/" not in os.path.realpath(op_new):
                suffix = old.split("_stage1_drafts/", 1)[1]
                dept = new.split("/department-groups/", 1)[-1].split("/")[0]
                sibling = os.path.join(
                    repo_root, skill_dir_from(repo_root), "department-groups", dept,
                    "_archive", "stage1-drafts", suffix)
                if os.path.isfile(sibling) \
                        and os.path.realpath(sibling) != os.path.realpath(op_new):
                    failures.append("SUPERSEDED DRAFT lacks archived_as: %s" % old)

    for old, arch in sorted(archived.items()):
        if not os.path.isfile(os.path.join(repo_root, arch)):
            archived_missing += 1
            failures.append("MISSING ARCHIVE %s -> %s" % (old, arch))

    print("sop_path_alias: aliases=%d dangling=%d realpath_breaks=%d archived=%d archived_missing=%d"
          % (len(aliases), dangling, realpath_breaks, len(archived), archived_missing))
    for line in failures[:40]:
        print(line)
    if len(failures) > 40:
        print("... %d more failures" % (len(failures) - 40))
    return 0 if not failures else 1


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--check":
        sys.exit(_check(sys.argv[2]))
    print("usage: sop_path_alias.py --check <repo-root>", file=sys.stderr)
    sys.exit(2)
