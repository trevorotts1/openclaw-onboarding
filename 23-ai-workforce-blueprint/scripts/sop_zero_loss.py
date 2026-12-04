#!/usr/bin/env python3
"""SOP zero-loss gate (workforce consolidation, row P-02; master section 5.4).

         --before  SOP-INVENTORY-BEFORE.jsonl  (sop_inventory.py output)
         --map     SOP-MAP.csv                 (key,sha256,path_before,specialty,
                                                home_department,path_after,action,...)
         --changes SOP-CHANGES.csv             (key,path,old_sha256,new_sha256,
                                                ledger_row,reason)
         --repo-root  a checkout to verify (onboarding, cc or 999)

The exit code is the verdict: 0 = no loss, 1 = loss, 2 = usage or IO error.

Using the same inventory walk as sop_inventory.py, for every BEFORE file of the
repository the checkout belongs to it proves:

  * the file exists AFTER at the map's ``path_after``;
  * its bytes are unchanged, or the changed bytes are listed in SOP-CHANGES.csv
    with that row's ledger id and the exact old/new hashes;
  * every BEFORE ``### SOP`` section (heading plus body hash) still exists AFTER;
  * AFTER file count is not below BEFORE;
  * the map has no empty ``home_department`` and no ``action`` other than keep.

Deletions are forbidden in release one. Only the repository matched by
``--repo-root`` is compared, so one gate run verifies one checkout.

Python 3 standard library only. Never edits the target.
"""

import argparse
import collections
import csv
import hashlib
import importlib.util
import json
import os
import sys


def load_inventory_module():
    """Import the sibling sop_inventory.py so both share one walk and one hash rule."""
    here = os.path.dirname(os.path.abspath(__file__))
    path = os.path.join(here, "sop_inventory.py")
    spec = importlib.util.spec_from_file_location("sop_inventory_for_zero_loss", path)
    if spec is None or spec.loader is None:
        raise SystemExit("error: cannot load %s" % path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def detect_repository(root):
    # 999 is checked first: it carries a vendored 23-ai-workforce-blueprint copy.
    if os.path.isdir(os.path.join(root, ".claude", "skills", "signature-presentation")):
        return "999"
    if os.path.isfile(os.path.join(root, "src", "lib", "sops-seed.ts")):
        return "cc"
    if os.path.isdir(os.path.join(root, "23-ai-workforce-blueprint")):
        return "onboarding"
    return None


def read_before(path):
    records = []
    with open(path, "r", encoding="utf-8") as fh:
        for lineno, line in enumerate(fh, 1):
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except ValueError as exc:
                raise SystemExit("error: %s line %d is not JSON: %s" % (path, lineno, exc))
            for key in ("repository", "path", "sha256"):
                if key not in rec:
                    raise SystemExit("error: %s line %d lacks %r" % (path, lineno, key))
            rec.setdefault("sections", [])
            rec.setdefault("starter_record_slugs", [])
            records.append(rec)
    return records


def read_map(path):
    with open(path, "r", encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))
    return [r for r in rows if any(v not in (None, "") for v in r.values())]


def read_changes(path):
    if not os.path.isfile(path):
        return []
    with open(path, "r", encoding="utf-8", newline="") as fh:
        return [r for r in csv.DictReader(fh) if any(v not in (None, "") for v in r.values())]


def map_repository(row):
    key = (row.get("key") or "").strip()
    if ":" in key:
        return key.split(":", 1)[0]
    # A bare key (leaf field) belongs to the row's file; read the prefix from path_before.
    path_before = (row.get("path_before") or "").strip()
    if path_before.startswith("src/lib/sops-seed.ts"):
        return "cc"
    if path_before.startswith(".claude/skills/") or "/universal-sops/" in path_before:
        return "999"
    return "onboarding"


def after_records(mod, repo, root):
    out = []
    for relscope in mod.SCOPES[repo]:
        for fp in mod.iter_files(root, relscope):
            out.append(mod.build_record(repo, root, fp))
    out.sort(key=lambda r: r["path"])
    return out


def main(argv):
    ap = argparse.ArgumentParser(description="SOP zero-loss gate (exit code is the verdict).")
    ap.add_argument("--before", required=True, help="SOP-INVENTORY-BEFORE.jsonl")
    ap.add_argument("--map", required=True, help="SOP-MAP.csv")
    ap.add_argument("--changes", required=True, help="SOP-CHANGES.csv")
    ap.add_argument("--repo-root", required=True, help="checkout to verify")
    args = ap.parse_args(argv)

    if not os.path.isdir(args.repo_root):
        print("error: --repo-root not a directory: %s" % args.repo_root, file=sys.stderr)
        return 2
    for needed in (args.before, args.map):
        if not os.path.isfile(needed):
            print("error: not found: %s" % needed, file=sys.stderr)
            return 2

    repo = detect_repository(args.repo_root)
    if repo is None:
        print("error: cannot tell the repository of %s (expected 23-ai-workforce-blueprint/,"
              " src/lib/sops-seed.ts, or .claude/skills/signature-presentation/)"
              % args.repo_root, file=sys.stderr)
        return 2

    before_all = read_before(args.before)
    map_rows = read_map(args.map)
    change_rows = read_changes(args.changes)
    mod = load_inventory_module()

    losses = []

    # Map sanity: a home for every row, keep only, and no duplicate key.
    seen_keys = collections.Counter()
    for row in map_rows:
        key = (row.get("key") or "").strip()
        seen_keys[key] += 1
        if not (row.get("home_department") or "").strip():
            losses.append("EMPTY_HOME map row %r has no home_department" % key)
        if (row.get("action") or "").strip() != "keep":
            losses.append("ACTION %r is %r, deletions and moves are forbidden in release one"
                          % (key, row.get("action")))
    for key, count in seen_keys.items():
        if key and count > 1:
            losses.append("DUPLICATE_KEY map key %r appears %d times" % (key, count))

    map_by_path = {}
    map_by_slug = {}
    slug_paths = set()
    for row in map_rows:
        if map_repository(row) != repo:
            continue
        key = (row.get("key") or "").strip()
        path_before = (row.get("path_before") or "").strip()
        if ":" in key:
            map_by_path[path_before] = row
        else:
            map_by_slug[key] = row
            slug_paths.add(path_before)

    changes_by_path = {}
    for row in change_rows:
        path = (row.get("path") or row.get("key") or "").strip()
        changes_by_path.setdefault(path, []).append(row)

    after = after_records(mod, repo, args.repo_root)
    after_by_path = {r["path"]: r for r in after}
    before = [r for r in before_all if r["repository"] == repo]

    if len(after) < len(before):
        losses.append("COUNT AFTER %d files is below BEFORE %d for %s"
                      % (len(after), len(before), repo))

    checked_files = 0
    checked_sections = 0
    for rec in before:
        path = rec["path"]
        row = map_by_path.get(path)
        if row is None and path in slug_paths:
            # CC starter records: the one file is mapped by its slug rows.
            row = {"path_after": path}
        if row is None:
            losses.append("UNMAPPED %s:%s has no file row in the map" % (repo, path))
            continue
        path_after = (row.get("path_after") or "").strip() or path
        nxt = after_by_path.get(path_after)
        if nxt is None:
            losses.append("MISSING %s: BEFORE file %s is gone AFTER (looked at %s)"
                          % (repo, path, path_after))
            continue
        checked_files += 1

        if nxt["sha256"] != rec["sha256"]:
            listed = [c for c in changes_by_path.get(path_after, [])
                      if (c.get("old_sha256") or "").strip() == rec["sha256"]
                      and (c.get("new_sha256") or "").strip() == nxt["sha256"]
                      and (c.get("ledger_row") or "").strip()]
            if not listed:
                losses.append("BYTES %s:%s changed (old %s new %s) and is not listed in "
                              "SOP-CHANGES.csv with its old/new hashes and ledger row"
                              % (repo, path_after, rec["sha256"], nxt["sha256"]))

        available = collections.Counter(
            (s.get("heading"), s.get("body_sha256")) for s in nxt["sections"])
        for sec in rec["sections"]:
            ident = (sec.get("heading"), sec.get("body_sha256"))
            checked_sections += 1
            if available[ident] > 0:
                available[ident] -= 1
            else:
                losses.append("SECTION %s:%s lost section %r (body %s)"
                              % (repo, path_after, sec.get("heading"), sec.get("body_sha256")))

        # CC starter records live inside one TS file and are keyed by slug in the map.
        for slug in rec.get("starter_record_slugs", []):
            if slug not in nxt.get("starter_record_slugs", []):
                losses.append("SLUG %s: starter record %r is gone from %s"
                              % (repo, slug, path_after))

    for slug, row in sorted(map_by_slug.items()):
        path_after = (row.get("path_after") or "").strip() or (row.get("path_before") or "").strip()
        nxt = after_by_path.get(path_after)
        if nxt is None:
            losses.append("MISSING %s: mapped record %r file %s is gone AFTER"
                          % (repo, slug, path_after))
        elif slug not in nxt.get("starter_record_slugs", []):
            losses.append("SLUG %s: mapped starter record %r is gone from %s"
                          % (repo, slug, path_after))

    print("sop_zero_loss: repo=%s root=%s before_files=%d after_files=%d "
          "files_checked=%d sections_checked=%d losses=%d"
          % (repo, os.path.abspath(args.repo_root), len(before), len(after),
             checked_files, checked_sections, len(losses)))
    for line in losses:
        print("LOSS " + line)
    if losses:
        print("RESULT FAIL")
        return 1
    print("RESULT PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
