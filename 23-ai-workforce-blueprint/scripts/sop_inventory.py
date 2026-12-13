#!/usr/bin/env python3
"""SOP inventory: BEFORE and AFTER (workforce consolidation, rows R-00 / P-01).

Walks every file in the fixed scopes across the three repositories and writes
one JSONL line per file:

    repository, path (repository-relative), sha256 of file bytes, byte size,
    count of ``^### SOP`` headings, and for each heading the heading text and
    the SHA-256 of that section's body.

The walk is deterministic and location-independent: running the same script in
``--after`` mode against a clone at a different path on identical bytes produces
byte-identical output, which is what P-01 compares.

Usage:
    sop_inventory.py --onboarding CLONE --cc CLONE --999 CLONE --out FILE.jsonl
    sop_inventory.py --after CLONE --out FILE.jsonl [--cc CLONE --999 CLONE]

``--verify`` checks the five frozen control numbers from master document
section 5 (539 / 149 / 2970 / 320 / 498) and exits 3 if they do not reproduce.
Never change the numbers; fix the walk.

Python 3 standard library only. Exit 0 success, 2 usage/IO, 3 verify mismatch.
"""

import argparse
import hashlib
import json
import os
import re
import sys

# Fixed scopes, relative to each repository root. Order is the output order.
SCOPES = {
    "onboarding": [
        "23-ai-workforce-blueprint/templates/role-library",
        "23-ai-workforce-blueprint/master-orchestrator-dept",
        "23-ai-workforce-blueprint/suggested-roles",
        # Physical SOP move (SUP-1796395796): files relocated into their
        # department home must stay in the inventory the zero-loss gate walks.
        # Listed once: a second entry walked the same tree twice (F-11, I-33).
        "23-ai-workforce-blueprint/department-groups",
        "universal-sops",
        "42-personal-assistant-library",
        "22-book-to-persona-coaching-leadership-system/personas",
    ],
    "cc": [
        "src/lib/sops-seed.ts",
    ],
    "999": [
        ".claude/skills/signature-presentation",
        "universal-sops",
    ],
}
REPO_ORDER = {"onboarding": 0, "cc": 1, "999": 2}

ROLE_LIBRARY = "23-ai-workforce-blueprint/templates/role-library"
INDEX_PREFIX = "23-ai-workforce-blueprint/"

# Frozen control numbers, master document section 5 (measured December 3).
EXPECTED = {
    # indexed_role_files 539 -> 538 (CATALOG-BRAND-REMOVAL-20261213: removed one client-branded
    # shared-catalog role). Other frozen numbers predate later library growth and
    # are left untouched here; --verify is a manual control-number check, not CI.
    "indexed_role_files": 538,
    "indexed_sop_files": 149,
    "role_sop_sections": 2970,
    "sop_sop_sections": 320,
    "unindexed_markdown_files": 498,
}

HEADING = re.compile(rb"^### SOP.*$", re.M)
BOUNDARY = re.compile(rb"^#{1,3} ", re.M)
SLUG = re.compile(r"slug:\s*'([^']+)'")


def sections(data):
    """Return [{heading, body_sha256}] for every ^### SOP heading in data."""
    out = []
    for m in HEADING.finditer(data):
        start = m.end()
        if data[start:start + 2] == b"\r\n":
            start += 2
        elif data[start:start + 1] == b"\n":
            start += 1
        nxt = BOUNDARY.search(data, start)
        end = nxt.start() if nxt else len(data)
        body = data[start:end]
        heading = data[m.start():m.end()].decode("utf-8", "replace").rstrip("\r")
        out.append({
            "heading": heading,
            "body_sha256": hashlib.sha256(body).hexdigest(),
        })
    return out


def _resolves_inside(root, fp):
    """True for a regular file, or a symlink whose target resolves under root.

    Alias-aware since the department move (SUP-1796395796): each moved SOP
    keeps a relative symlink at its pre-move path so old paths still resolve.
    Only in-tree aliases count; a link escaping the checkout is never read.
    """
    if not os.path.isfile(fp):
        return False
    if not os.path.islink(fp):
        return True
    real_root = os.path.realpath(root)
    real_fp = os.path.realpath(fp)
    return real_fp == real_root or real_fp.startswith(real_root + os.sep)


def iter_files(root, relscope):
    """Yield regular files and in-tree symlink aliases under root/relscope, sorted.

    ``followlinks=True`` (F-11, I-33): five folder aliases under
    ``templates/role-library`` point into ``department-groups``. Without
    following them the walk silently skipped 84 real files, so the zero-loss
    gate could not see them at all. ``_resolves_inside`` still refuses a link
    that leaves the checkout.
    """
    target = os.path.join(root, relscope)
    if _resolves_inside(root, target) and not os.path.isdir(target):
        yield target
        return
    if not os.path.isdir(target):
        return
    for dirpath, dirnames, filenames in os.walk(target, followlinks=True):
        dirnames.sort()
        for name in sorted(filenames):
            fp = os.path.join(dirpath, name)
            if _resolves_inside(root, fp):
                yield fp


def build_record(repo, root, fp):
    rel = os.path.relpath(fp, root).replace(os.sep, "/")
    with open(fp, "rb") as fh:
        data = fh.read()
    secs = sections(data)
    rec = {
        "repository": repo,
        "path": rel,
        "sha256": hashlib.sha256(data).hexdigest(),
        "bytes": len(data),
        "sop_headings": len(secs),
        "sections": secs,
    }
    if repo == "cc" and rel == "src/lib/sops-seed.ts":
        rec["starter_record_slugs"] = SLUG.findall(data.decode("utf-8", "replace"))
    return rec


def summarize(records, onboarding_root):
    """Compute the section-5 control numbers from the inventory records."""
    paths = {r["path"] for r in records if r["repository"] == "onboarding"}
    by_path = {r["path"]: r for r in records if r["repository"] == "onboarding"}

    role_paths, sop_paths = set(), set()
    # WF-16: guides/persona_lists/support_docs/templates/drafts are indexed
    # library documents too, so they count as indexed (unindexed must reach 0).
    library_paths = set()
    index_path = os.path.join(onboarding_root, ROLE_LIBRARY, "_index.json")
    if os.path.isfile(index_path):
        with open(index_path, "rb") as fh:
            idx = json.load(fh)
        role_paths = {INDEX_PREFIX + r["path"] for r in idx.get("roles", [])}
        sop_paths = {INDEX_PREFIX + r["path"] for r in idx.get("sops", [])}
        for key in ("guides", "persona_lists", "support_docs", "templates", "drafts"):
            library_paths |= {INDEX_PREFIX + e["path"] for e in idx.get(key, [])}

    indexed_role_files = len(role_paths & paths)
    indexed_sop_files = len(sop_paths & paths)
    role_sections = sum(by_path[p]["sop_headings"] for p in role_paths & paths)
    sop_sections = sum(by_path[p]["sop_headings"] for p in sop_paths & paths)

    # Only files whose REAL home is the role library count here. Since
    # ``iter_files`` follows folder aliases (F-11), the same bytes also arrive
    # spelled through ``role-library/social-media`` etc.; those are old-path
    # views of a file that lives under department-groups, and their index entry
    # is the physical one. Counting the alias spelling would report every moved
    # file as unindexed.
    real_library = os.path.realpath(os.path.join(onboarding_root, ROLE_LIBRARY))
    lib_records = [r for r in records if r["repository"] == "onboarding"
                   and (r["path"] == ROLE_LIBRARY or r["path"].startswith(ROLE_LIBRARY + "/"))
                   and os.path.realpath(os.path.join(onboarding_root, r["path"]))
                   .startswith(real_library + os.sep)]
    lib_md = [r for r in lib_records if r["path"].endswith(".md")]
    unindexed = [r for r in lib_md if r["path"] not in role_paths
                 and r["path"] not in sop_paths
                 and r["path"] not in library_paths]

    breakdown = {"_stage1_drafts": 0, "presentations": 0,
                 "how-to-use-this-department.md": 0, "governing-personas.md": 0,
                 "other": 0}
    for r in unindexed:
        tail = r["path"][len(ROLE_LIBRARY) + 1:]
        first = tail.split("/", 1)[0]
        base = r["path"].rsplit("/", 1)[-1]
        if first == "_stage1_drafts":
            breakdown["_stage1_drafts"] += 1
        elif first == "presentations":
            breakdown["presentations"] += 1
        elif base == "how-to-use-this-department.md":
            breakdown["how-to-use-this-department.md"] += 1
        elif base == "governing-personas.md":
            breakdown["governing-personas.md"] += 1
        else:
            breakdown["other"] += 1

    totals = {k: sum(1 for r in lib_md if r["path"].rsplit("/", 1)[-1] == k)
              for k in ("how-to-use-this-department.md", "governing-personas.md")}
    stage1_sections = sum(r["sop_headings"] for r in unindexed
                          if r["path"].startswith(ROLE_LIBRARY + "/_stage1_drafts/"))

    return {
        "indexed_role_files": indexed_role_files,
        "indexed_sop_files": indexed_sop_files,
        "role_sop_sections": role_sections,
        "sop_sop_sections": sop_sections,
        "unindexed_markdown_files": len(unindexed),
        "unindexed_breakdown": breakdown,
        "how_to_use_total": totals["how-to-use-this-department.md"],
        "governing_personas_total": totals["governing-personas.md"],
        "stage1_drafts_sections": stage1_sections,
        "role_library_total_files": len(lib_records),
        "role_library_markdown_files": len(lib_md),
    }


def main(argv):
    ap = argparse.ArgumentParser(description="SOP inventory (BEFORE / AFTER).")
    ap.add_argument("--onboarding", help="onboarding repository root")
    ap.add_argument("--cc", help="command-center repository root")
    ap.add_argument("--999", dest="n999", help="999-setup repository root")
    ap.add_argument("--after", metavar="CLONE",
                    help="AFTER mode: onboarding clone root (overrides --onboarding)")
    ap.add_argument("--out", required=True, help="output JSONL path")
    ap.add_argument("--verify", action="store_true",
                    help="fail unless the five section-5 control numbers reproduce")
    args = ap.parse_args(argv)

    roots = []
    if args.after:
        roots.append(("onboarding", args.after))
        if args.cc:
            roots.append(("cc", args.cc))
        if args.n999:
            roots.append(("999", args.n999))
    else:
        if not args.onboarding:
            ap.error("--onboarding is required unless --after is given")
        roots.append(("onboarding", args.onboarding))
        if args.cc:
            roots.append(("cc", args.cc))
        if args.n999:
            roots.append(("999", args.n999))

    records = []
    per_repo = {}
    for repo, root in roots:
        if not os.path.isdir(root):
            print("error: %s root not found: %s" % (repo, root), file=sys.stderr)
            return 2
        count = 0
        for relscope in SCOPES[repo]:
            for fp in iter_files(root, relscope):
                records.append(build_record(repo, root, fp))
                count += 1
        per_repo[repo] = count

    records.sort(key=lambda r: (REPO_ORDER.get(r["repository"], 99), r["path"]))

    out_dir = os.path.dirname(os.path.abspath(args.out))
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
    digest = hashlib.sha256()
    with open(args.out, "w", encoding="utf-8", newline="\n") as fh:
        for rec in records:
            line = json.dumps(rec, sort_keys=True, ensure_ascii=False) + "\n"
            fh.write(line)
            digest.update(line.encode("utf-8"))

    onboarding_root = dict(roots).get("onboarding")
    summary = summarize(records, onboarding_root) if onboarding_root else {}

    print("files: " + ", ".join("%s=%d" % (k, per_repo[k]) for k in sorted(per_repo)))
    if summary:
        for key in ("indexed_role_files", "indexed_sop_files", "role_sop_sections",
                    "sop_sop_sections", "unindexed_markdown_files"):
            print("%s=%d" % (key, summary[key]))
        b = summary["unindexed_breakdown"]
        print("unindexed_breakdown: _stage1_drafts=%d presentations=%d "
              "how-to-use-this-department.md=%d (total %d) "
              "governing-personas.md=%d (total %d) other=%d"
              % (b["_stage1_drafts"], b["presentations"],
                 b["how-to-use-this-department.md"], summary["how_to_use_total"],
                 b["governing-personas.md"], summary["governing_personas_total"],
                 b["other"]))
        print("stage1_drafts_sections=%d" % summary["stage1_drafts_sections"])
        print("role_library_total_files=%d role_library_markdown_files=%d"
              % (summary["role_library_total_files"], summary["role_library_markdown_files"]))
    cc_slugs = [s for r in records if r["repository"] == "cc"
                and "starter_record_slugs" in r for s in r["starter_record_slugs"]]
    if cc_slugs:
        print("cc_starter_records=%d" % len(cc_slugs))
    print("out=%s" % os.path.abspath(args.out))
    print("jsonl_sha256=%s" % digest.hexdigest())
    print("SUMMARY_JSON " + json.dumps(summary, sort_keys=True))

    if args.verify:
        bad = {k: (summary.get(k), v) for k, v in EXPECTED.items() if summary.get(k) != v}
        if bad:
            print("VERIFY FAIL " + json.dumps(bad, sort_keys=True), file=sys.stderr)
            return 3
        print("VERIFY PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
