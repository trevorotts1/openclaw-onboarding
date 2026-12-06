#!/usr/bin/env python3
"""SOP no-lost-lines guard (SUP-1796514729, lane a).

Every non-blank SOP line that existed in the start inventory must still exist
SOMEWHERE in the current tree. Lines may move files (the department
consolidation physically relocated SOPs), so the comparison is per line over the
whole checkout, never per path: a line counts as present if any file in the tree
still carries it.

What is checked
---------------
* The start inventory is the same frozen baseline ``sop_zero_loss.py`` reads:
  ``23-ai-workforce-blueprint/department-groups/_baseline/SOP-INVENTORY-BEFORE.jsonl``
  (plain or ``.gz``; ``--baseline`` / ``--before`` override it the same way).
* The inventory records per-file SHA-256, not lines, so the start bytes are read
  back from the consolidation start pin (``1fdaa68d``, the documented pin the
  resume fixture and the end-to-end proof already use). Every file's bytes are
  verified against the baseline SHA-256 before its lines are trusted, so a wrong
  or drifted pin cannot silently loosen the guard.
* Only Markdown records (``*.md``) contribute lines: those are the SOP prose.
* A line is "content" when, after whitespace normalisation, it is non-empty and
  contains at least one letter or digit. Punctuation-only rules and blank lines
  are not content and are ignored (same non-content rule the SOP tooling uses).

Verdict via exit code: 0 = no line lost, 1 = line(s) lost (or baseline/pin
unavailable: an unarmed guard never looks green), 2 = usage/IO error.

Python 3 standard library only. Never edits the target.

    sop_no_lost_lines.py --repo-root .
    sop_no_lost_lines.py --repo-root . --pin 1fdaa68d --limit 20
"""

import argparse
import gzip
import hashlib
import json
import os
import subprocess
import sys

BASELINE_DIR = os.path.join("23-ai-workforce-blueprint", "department-groups", "_baseline")
BEFORE_NAME = "SOP-INVENTORY-BEFORE.jsonl"
DEFAULT_PIN = os.environ.get("WFC_START_PIN", "").strip() or "1fdaa68d041a60f8f70a622094ab4a7921d4cfbf"
# The pin is the documented workforce-consolidation start (1fdaa68d); the
# end-to-end proof and the resume fixture use the same commit.
SKIP_DIRS = {".git", "__pycache__", ".mypy_cache", ".pytest_cache", "node_modules"}


def open_baseline(path):
    if path.endswith(".gz"):
        return gzip.open(path, "rt", encoding="utf-8", newline="")
    return open(path, "r", encoding="utf-8", newline="")


def resolve_baseline(repo_root, args):
    """Return (path or None, missing reason). Mirrors sop_zero_loss.py."""
    if args.before:
        return (args.before, None) if os.path.isfile(args.before) else (
            None, "--before not found: %s" % args.before)
    folder = args.baseline or os.path.join(repo_root, BASELINE_DIR)
    for candidate in (os.path.join(folder, BEFORE_NAME),
                      os.path.join(folder, BEFORE_NAME + ".gz")):
        if os.path.isfile(candidate):
            return candidate, None
    return None, "baseline %s lacks %s(.gz)" % (folder, BEFORE_NAME)


def detect_repository(root):
    if os.path.isdir(os.path.join(root, ".claude", "skills", "signature-presentation")):
        return "999"
    if os.path.isfile(os.path.join(root, "src", "lib", "sops-seed.ts")):
        return "cc"
    if os.path.isdir(os.path.join(root, "23-ai-workforce-blueprint")):
        return "onboarding"
    return None


def read_before(path):
    records = []
    with open_baseline(path) as fh:
        for lineno, line in enumerate(fh, 1):
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except ValueError as exc:
                raise SystemExit("error: %s line %d is not JSON: %s" % (path, lineno, exc))
            if "repository" not in rec or "path" not in rec or "sha256" not in rec:
                raise SystemExit("error: %s line %d lacks repository/path/sha256"
                                 % (path, lineno))
            records.append(rec)
    return records


def normalize(line):
    return " ".join(line.split())


def is_content(norm):
    return bool(norm) and any(c.isalnum() for c in norm)


def start_bytes(repo_root, pin, paths):
    """Read many `<pin>:<path>` blobs through one `git cat-file --batch`.

    Returns {path: bytes} for the paths the pin has; a path the pin cannot read
    is returned in a second dict so the caller can fail closed. A path holding a
    newline cannot be expressed in the batch protocol and is reported unresolved.
    """
    unresolved = {}
    wanted = []
    for path in sorted(set(paths)):
        if "\n" in path:
            unresolved[path] = "path contains a newline"
            continue
        wanted.append(path)
    if not wanted:
        return {}, unresolved
    proc = subprocess.Popen(["git", "-C", repo_root, "cat-file", "--batch"],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE)
    out = {}
    stdin = "".join("%s:%s\n" % (pin, p) for p in wanted).encode("utf-8")
    stdout, stderr = proc.communicate(stdin)
    if proc.returncode != 0:
        raise SystemExit("error: git cat-file failed at pin %s: %s"
                         % (pin, stderr.decode("utf-8", "replace").strip()))
    pos = 0
    for path in wanted:
        end = stdout.find(b"\n", pos)
        if end < 0:
            unresolved[path] = "truncated batch output"
            break
        header = stdout[pos:end].decode("utf-8", "replace")
        pos = end + 1
        parts = header.split()
        if len(parts) != 3:
            unresolved[path] = "not in pin %s (%s)" % (pin[:8], header)
            continue
        size = int(parts[2])
        out[path] = stdout[pos:pos + size]
        pos += size + 1  # trailing newline after the blob
    return out, unresolved


def walk_tree(root):
    """Yield every regular file under root whose real path stays inside root."""
    real_root = os.path.realpath(root)
    for dirpath, dirnames, filenames in os.walk(root, followlinks=True):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        for name in sorted(filenames):
            fp = os.path.join(dirpath, name)
            real = os.path.realpath(fp)
            if real != real_root and not real.startswith(real_root + os.sep):
                continue
            if os.path.isfile(fp):
                yield fp


def tree_lines(root, needed):
    """Set of `needed` lines that still appear anywhere under root."""
    found = set()
    for fp in walk_tree(root):
        try:
            with open(fp, "rb") as fh:
                data = fh.read()
        except OSError:
            continue
        if not data:
            continue
        text = data.decode("utf-8", "ignore")
        for raw in text.splitlines():
            norm = normalize(raw)
            if norm in needed:
                found.add(norm)
    return found


def main(argv):
    ap = argparse.ArgumentParser(description="SOP no-lost-lines guard "
                                 "(exit code is the verdict).")
    ap.add_argument("--repo-root", required=True, help="checkout to verify")
    ap.add_argument("--baseline", help="folder holding the frozen baseline "
                    "(default: <repo-root>/%s)" % BASELINE_DIR)
    ap.add_argument("--before", help="override: SOP-INVENTORY-BEFORE.jsonl(.gz)")
    ap.add_argument("--pin", default=DEFAULT_PIN,
                    help="consolidation start pin (default %s; WFC_START_PIN overrides)"
                    % DEFAULT_PIN[:8])
    ap.add_argument("--limit", type=int, default=20,
                    help="how many lost lines to list (default 20)")
    args = ap.parse_args(argv)

    root = os.path.abspath(args.repo_root)
    if not os.path.isdir(root):
        print("error: --repo-root not a directory: %s" % root, file=sys.stderr)
        return 2

    before_path, reason = resolve_baseline(root, args)
    if before_path is None:
        print("LOSS BASELINE %s; a missing baseline is a failure on GitHub" % reason)
        print("sop_no_lost_lines: RESULT FAIL lost_lines=1")
        print("RESULT FAIL")
        return 1

    repo = detect_repository(root)
    if repo is None:
        print("error: cannot tell the repository of %s" % root, file=sys.stderr)
        return 2

    records = [r for r in read_before(before_path) if r["repository"] == repo]
    md_records = [r for r in records if r["path"].lower().endswith(".md")]
    if not md_records:
        print("LOSS no Markdown records for %s in %s" % (repo, before_path))
        print("sop_no_lost_lines: RESULT FAIL lost_lines=1")
        print("RESULT FAIL")
        return 1

    blobs, unresolved = start_bytes(root, args.pin, [r["path"] for r in md_records])

    needed = {}
    start_errors = []
    for rec in md_records:
        path = rec["path"]
        data = blobs.get(path)
        if data is None:
            start_errors.append("START %s unreadable at pin %s: %s"
                                % (path, args.pin[:8], unresolved.get(path, "unknown")))
            continue
        digest = hashlib.sha256(data).hexdigest()
        if digest != rec["sha256"]:
            start_errors.append("START %s bytes at pin %s hash %s, baseline says %s"
                                % (path, args.pin[:8], digest, rec["sha256"]))
            continue
        for raw in data.decode("utf-8", "ignore").splitlines():
            norm = normalize(raw)
            if is_content(norm) and norm not in needed:
                needed[norm] = path

    if start_errors:
        # An unproven start inventory must never look green.
        print("sop_no_lost_lines: repo=%s pin=%s start_inventory_errors=%d"
              % (repo, args.pin[:8], len(start_errors)))
        for line in start_errors[:args.limit]:
            print("LOSS " + line)
        print("sop_no_lost_lines: RESULT FAIL lost_lines=%d" % len(start_errors))
        print("RESULT FAIL")
        return 1

    found = tree_lines(root, needed)
    missing = [(path, line) for line, path in needed.items() if line not in found]
    missing.sort()

    print("sop_no_lost_lines: repo=%s root=%s pin=%s start_files=%d start_lines=%d "
          "lost_lines=%d" % (repo, root, args.pin[:8], len(md_records),
                             len(needed), len(missing)))
    for path, line in missing[:args.limit]:
        snippet = line if len(line) <= 160 else line[:157] + "..."
        print("LOST %s: %s" % (path, snippet))
    if len(missing) > args.limit:
        print("LOST ... %d more not shown (--limit)" % (len(missing) - args.limit))
    if missing:
        print("sop_no_lost_lines: RESULT FAIL lost_lines=%d" % len(missing))
        print("RESULT FAIL")
        return 1
    print("RESULT PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
