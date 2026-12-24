#!/usr/bin/env python3
"""Byte-identical SOP copy scan (workforce consolidation, F-11, I-33).

        sop_duplicate_scan.py --repo-root CHECKOUT
                              [--allowlist-only] [--baseline DIR]

The old check read ``DUPLICATE-GROUPS-43.csv`` and only re-hashed the 43 groups
that CSV already knew about, so a NEW copy of an SOP could never fail it. This
scans the tree instead:

  * hash every real file (not a symlink) under ``department-groups`` and under
    every old SOP home: ``universal-sops``, ``42-personal-assistant-library``,
    ``22-book-to-persona-coaching-leadership-system/personas``,
    ``templates/role-library``, ``suggested-roles``, ``master-orchestrator-dept``;
  * skip ONLY the ``department-groups/_baseline/`` record directory (the gate
    record: SOP-CHANGES.d fragments, the .gz archives, inventory and map). Those
    are ledger files, not SOPs; two feature branches can legitimately record the
    same row in separate fragments. Every other path is scanned exactly as before;
  * a real file reachable twice through a folder alias is hashed once
    (realpath key), so aliases are not mistaken for copies;
  * group the files by SHA-256 and fail on every group of two or more whose
    members are not all matched by a rule in ``ALLOWED``.

Each entry in ``ALLOWED`` is a named rule with a prose reason, so an exception
is auditable rather than a bare path. A new byte-identical pair that no rule
covers fails the gate, and the failure prints every path in the group.

Exit code is the verdict: 0 = no unallowed copy, 1 = copies found, 2 = usage/IO.

Python 3 standard library only. Never edits the target.
"""

import argparse
import collections
import hashlib
import os
import re
import sys

GROUPS_DIR = "23-ai-workforce-blueprint/department-groups"
PRESENTATIONS = "23-ai-workforce-blueprint/templates/role-library/presentations/"
ROLE_LIBRARY = "23-ai-workforce-blueprint/templates/role-library/"
SLIDE_SOPS = PRESENTATIONS + "sops/"
VENDOR_PERSONAS = "presentation_job/persona_service/resources/personas/personas/"

# Old SOP homes (F-11 wording: "the old SOP homes"). department-groups is added
# separately because it is the destination tree the scan must also cover.
# Gate RECORD directory, not an SOP home: never scanned for copies. Narrowest
# possible exclusion (exactly this one directory under department-groups).
BASELINE_DIR = GROUPS_DIR + "/_baseline"

OLD_HOMES = (
    "universal-sops",
    "42-personal-assistant-library",
    "22-book-to-persona-coaching-leadership-system/personas",
    "23-ai-workforce-blueprint/templates/role-library",
    "23-ai-workforce-blueprint/suggested-roles",
    "23-ai-workforce-blueprint/master-orchestrator-dept",
)


def _dept_split(path):
    """(department, inner) for a department-groups path, else (None, path)."""
    prefix = GROUPS_DIR + "/"
    if not path.startswith(prefix):
        return None, path
    rest = path[len(prefix):]
    if "/" not in rest:
        return None, path
    department, inner = rest.split("/", 1)
    if department == "_baseline":
        return None, path
    return department, inner


def _rule_presentations_twin(paths):
    """A moved presentation file and its pre-move role-library twin.

    I-13/F-09: the physical move copied the 700 presentation files into
    creative-media and left the old role-library path real (not a link) until
    F-09 collapses the pair. Same file name, same department, one spelling
    under department-groups and one at the role-library root.
    """
    if len(paths) != 2:
        return False
    split = [_dept_split(p) for p in paths]
    inside = [s for s in split if s[0]]
    outside = [s for s in split if not s[0]]
    if len(inside) != 1 or len(outside) != 1:
        return False
    return inside[0][1] == outside[0][1] and inside[0][1].startswith(PRESENTATIONS)


def _rule_stage1_archive(paths):
    """A department's archived stage-1 draft and the live copy it was archived from.

    An archive holds the old bytes by definition, so a draft promoted into the
    role library unchanged is byte-identical to its archive. Only that shape is
    allowed: one member under ``_archive/stage1-drafts/``, the other with the
    identical relative tail under the role library, in the SAME department.
    """
    if len(paths) != 2:
        return False
    split = [_dept_split(p) for p in paths]
    if not all(s[0] for s in split) or split[0][0] != split[1][0]:
        return False
    archive_prefix = "_archive/stage1-drafts/"
    archived = [s[1] for s in split if s[1].startswith(archive_prefix)]
    live = [s[1] for s in split if not s[1].startswith(archive_prefix)]
    if len(archived) != 1 or len(live) != 1:
        return False
    rest = archived[0][len(archive_prefix):]
    return live[0].startswith(ROLE_LIBRARY) and live[0].endswith("/" + rest)


def _rule_persona_vendor_copy(paths):
    """A persona blueprint copied into the presentation job's vendored tree.

    The Skills 48/51 presentation job ships its own ``personas/`` resources
    copy; the same blueprint also lives in Skill 22 (and, after the move, under
    Quality-Reliability). One slug, one vendored copy of it.
    """
    if not all(p.endswith("/persona-blueprint.md") for p in paths):
        return False
    if len({p.split("/")[-2] for p in paths}) != 1:
        return False
    if not any(VENDOR_PERSONAS in p for p in paths):
        return False
    return all("/personas/" in p for p in paths)


def _rule_slide_sop_pair(paths):
    """A slide-craft SOP and its role-library presentations twin.

    Four ``SOP-SLIDE-0N-*`` files exist both under the presentations role
    library and under ``universal-sops/presentation-slide-craft``. Same file
    name, same department bucket.
    """
    if len(paths) != 2:
        return False
    split = [_dept_split(p) for p in paths]
    if not all(s[0] for s in split) or split[0][0] != split[1][0]:
        return False
    inner = sorted(s[1] for s in split)
    if not inner[0].startswith(SLIDE_SOPS):
        return False
    if not inner[1].startswith("universal-sops/presentation-slide-craft/"):
        return False
    return inner[0].split("/")[-1] == inner[1].split("/")[-1]


# Three build outputs of the interview app: the deployed snapshot and the page
# source it was rendered from. Explicit because a name rule would hide a real
# copy elsewhere; a rename of either path fails the gate on purpose.
_EXACT_GROUPS = (
    frozenset((
        GROUPS_DIR + "/creative-media/" + PRESENTATIONS +
        "intake/interview-app/deployed-r2/public/index.html",
        GROUPS_DIR + "/creative-media/" + PRESENTATIONS +
        "intake/interview-app/pages/index.html",
    )),
    frozenset((
        GROUPS_DIR + "/creative-media/" + PRESENTATIONS +
        "intake/interview-app/deployed-r2/src/tenant.js",
        GROUPS_DIR + "/creative-media/" + PRESENTATIONS +
        "intake/interview-app/worker/src/tenant.js",
    )),
    # lib.js: shared pure logic for both workers, synced deployed-beside-
    # worker like tenant.js above (82d741d6f gave worker the cond.in support
    # deployed-r2 already had, making the two copies byte-identical).
    frozenset((
        GROUPS_DIR + "/creative-media/" + PRESENTATIONS +
        "intake/interview-app/deployed-r2/src/lib.js",
        GROUPS_DIR + "/creative-media/" + PRESENTATIONS +
        "intake/interview-app/worker/src/lib.js",
    )),
)


def _rule_interview_app_build(paths):
    """The interview app's deployed snapshot beside its render source."""
    return frozenset(paths) in _EXACT_GROUPS


ALLOWED = (
    ("presentations-twin", _rule_presentations_twin),
    ("stage1-archive-twin", _rule_stage1_archive),
    ("persona-vendor-copy", _rule_persona_vendor_copy),
    ("slide-sop-pair", _rule_slide_sop_pair),
    ("interview-app-build", _rule_interview_app_build),
)


def real_files(root):
    """Every real file under the scan homes, one entry per realpath, sorted."""
    seen = set()
    out = []
    for home in (GROUPS_DIR,) + OLD_HOMES:
        base = os.path.join(root, home)
        if not os.path.isdir(base):
            continue
        for dirpath, dirnames, filenames in os.walk(base, followlinks=False):
            dirnames.sort()
            reldir = os.path.relpath(dirpath, root).replace(os.sep, "/")
            if reldir == BASELINE_DIR or reldir.startswith(BASELINE_DIR + "/"):
                dirnames[:] = []
                continue
            for name in sorted(filenames):
                fp = os.path.join(dirpath, name)
                if os.path.islink(fp) or not os.path.isfile(fp):
                    continue
                key = os.path.realpath(fp)
                if key in seen:
                    continue
                seen.add(key)
                out.append(os.path.relpath(fp, root).replace(os.sep, "/"))
    out.sort()
    return out


def scan(root):
    """Return (checked, groups) with groups = [(sha256, [paths])] for copies."""
    by_hash = collections.defaultdict(list)
    files = real_files(root)
    for rel in files:
        with open(os.path.join(root, rel), "rb") as fh:
            by_hash[hashlib.sha256(fh.read()).hexdigest()].append(rel)
    groups = sorted((h, sorted(p)) for h, p in by_hash.items() if len(p) > 1)
    return len(files), groups


def classify(paths):
    """Name of the first allowlist rule that covers this group, else None."""
    for name, rule in ALLOWED:
        if rule(paths):
            return name
    return None


def main(argv):
    ap = argparse.ArgumentParser(description="Byte-identical SOP copy scan (exit code is the verdict).")
    ap.add_argument("--repo-root", required=True, help="checkout to scan")
    ap.add_argument("--allowlist-only", action="store_true",
                    help="print the allowlist and exit 0 (documentation helper)")
    args = ap.parse_args(argv)

    if args.allowlist_only:
        for name, rule in ALLOWED:
            print("%-22s %s" % (name, (rule.__doc__ or "").strip().splitlines()[0]))
        return 0

    if not os.path.isdir(args.repo_root):
        print("error: --repo-root not a directory: %s" % args.repo_root, file=sys.stderr)
        return 2

    checked, groups = scan(args.repo_root)
    allowed = collections.Counter()
    failures = []
    for sha, paths in groups:
        name = classify(paths)
        if name is None:
            failures.append((sha, paths))
        else:
            allowed[name] += 1

    print("sop_duplicate_scan: root=%s real_files=%d duplicate_groups=%d allowed=%d unallowed=%d"
          % (os.path.abspath(args.repo_root), checked, len(groups), len(groups) - len(failures),
             len(failures)))
    if allowed:
        print("  allowlist: " + ", ".join("%s=%d" % (k, allowed[k]) for k in sorted(allowed)))
    for sha, paths in failures:
        print("COPY %s (%d files)" % (sha[:16], len(paths)))
        for path in paths:
            print("       " + path)
    if failures:
        print("RESULT FAIL")
        return 1
    print("RESULT PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
