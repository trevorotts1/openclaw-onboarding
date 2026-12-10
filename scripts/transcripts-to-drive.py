#!/usr/bin/env python3
"""transcripts-to-drive.py - copy Claude session transcripts to the portable drive, incrementally.

WHY (Trevor order R23, Dec 9 2026: "transcripts copied to the drive every 30 minutes". The audit
found the transcripts folder empty and 1.2 GB of build transcripts destroyed by the Dec 7 home-folder
wipe). Without a scheduled copy, every Claude session's transcript lives only under the internal disk
(`~/.claude/projects`, `~/.claude-nine/projects`) and one wipe loses the record of what was built.

WHAT IT DOES
  1. Walks every --source project folder READ-ONLY and mirrors regular files under --dest/<label>/<slug>/.
     Symlinks are skipped, and so is any file whose real path is already inside --dest (the earlier
     one-off move left links pointing into the drive; copying those back over themselves is a no-op).
  2. Copies only what changed: a file is copied when the dest copy is missing or its size differs or the
     source is newer. Every copy goes to a temp name in the dest folder and is renamed into place, so a
     reader never sees a half-written transcript.
  3. Writes <dest>/transcripts-report.json (atomic) with the LOCAL folder's size, bytes copied, and the
     age of the newest copy, judged against --max-age-seconds (default 1800 = 30 minutes). Prints one
     summary line.
  4. NEVER deletes anything, in the source or in the dest. Deleting old transcripts is R22/R24 and
     Trevor's call, not this script's.

Reads only the source folders; writes only --dest. Exit: 0 ran (or nothing to do) | 1 a copy failed |
2 destination unusable (missing and uncreatable, a file, or not writable).
"""
import argparse
import json
import os
import shutil
import sys
import time

REPORT = "transcripts-report.json"
TMP_SUFFIX = ".tmp-transcripts-copy"


def default_sources():
    home = os.path.expanduser("~")
    return [os.path.join(home, d, "projects") for d in (".claude", ".claude-nine")]


def default_dest():
    dest = os.environ.get("TRANSCRIPTS_DRIVE_DIR")
    if dest:
        return dest
    root = os.environ.get("PORTABLE_GIT_ROOT")
    return os.path.join(root, "claude-transcripts") if root else None


def same_file(a, b):
    try:
        return os.path.realpath(a) == os.path.realpath(b)
    except OSError:
        return False


def inside(path, parent):
    try:
        path, parent = os.path.realpath(path), os.path.realpath(parent)
    except OSError:
        return False
    return path == parent or path.startswith(parent.rstrip(os.sep) + os.sep)


def label_of(source):
    """Label the copy folder by the tool's own folder name (.claude, .claude-nine), not 'projects'."""
    src = os.path.normpath(source)
    if os.path.basename(src) in ("projects", "tasks", "sessions"):
        return os.path.basename(os.path.dirname(src)).lstrip(".") or "transcripts"
    return os.path.basename(src).lstrip(".") or "transcripts"


def walk_source(source, dest):
    """Yield (src_path, rel_path) for regular files, skipping symlinks and anything already in dest."""
    for dirpath, dirnames, filenames in os.walk(source, followlinks=False):
        dirnames.sort()
        for name in sorted(filenames):
            src = os.path.join(dirpath, name)
            if os.path.islink(src) or not os.path.isfile(src):
                continue
            if inside(src, dest):
                continue
            yield src, os.path.relpath(src, source)


def copy_if_changed(src, dst):
    """True when copied, False when already current. Raises OSError upward."""
    st = os.stat(src)
    try:
        d = os.stat(dst)
        if d.st_size == st.st_size and d.st_mtime >= st.st_mtime:
            return False
    except FileNotFoundError:
        pass
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    tmp = dst + TMP_SUFFIX
    shutil.copy2(src, tmp)
    os.replace(tmp, dst)
    return True


def tree_stats(root):
    files = total = newest = 0
    for dirpath, _dirnames, filenames in os.walk(root, followlinks=False):
        for name in filenames:
            p = os.path.join(dirpath, name)
            try:
                st = os.stat(p)
            except OSError:
                continue
            files += 1
            total += st.st_size
            newest = max(newest, st.st_mtime)
    return files, total, newest


def main(argv):
    ap = argparse.ArgumentParser(description="Copy Claude session transcripts to the portable drive.")
    ap.add_argument("--source", action="append", default=None,
                    help="project folder to read (repeatable; default ~/.claude/projects and ~/.claude-nine/projects)")
    ap.add_argument("--dest", default=default_dest(),
                    help="destination folder (default $TRANSCRIPTS_DRIVE_DIR, else $PORTABLE_GIT_ROOT/claude-transcripts)")
    ap.add_argument("--max-age-seconds", type=int, default=1800,
                    help="freshness contract recorded in the report (default 1800 = 30 minutes)")
    args = ap.parse_args(argv)

    if not args.dest:
        print("transcripts-to-drive: REFUSED: no destination. Pass --dest or set TRANSCRIPTS_DRIVE_DIR "
              "(or PORTABLE_GIT_ROOT). Nothing was written.", file=sys.stderr)
        return 2
    dest = os.path.abspath(args.dest)
    if os.path.exists(dest) and not os.path.isdir(dest):
        print("transcripts-to-drive: REFUSED: destination is a file, not a folder: %s" % dest, file=sys.stderr)
        return 2
    try:
        os.makedirs(dest, exist_ok=True)
    except OSError as e:
        print("transcripts-to-drive: REFUSED: cannot create destination %s (%s)" % (dest, e), file=sys.stderr)
        return 2
    if not os.access(dest, os.W_OK):
        print("transcripts-to-drive: REFUSED: destination not writable: %s" % dest, file=sys.stderr)
        return 2

    sources = args.source or default_sources()
    report = {"time": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "dest": dest,
              "max_age_seconds": args.max_age_seconds, "sources": [], "skipped_sources": [],
              "files_copied": 0, "files_unchanged": 0, "source_bytes": 0, "errors": []}
    rc = 0
    for source in sources:
        source = os.path.abspath(source)
        if not os.path.isdir(source):
            report["skipped_sources"].append({"path": source, "reason": "not a folder"})
            continue
        label = label_of(source)
        entry = {"path": source, "label": label, "files": 0, "bytes": 0, "copied": 0, "unchanged": 0}
        for src, rel in walk_source(source, dest):
            entry["files"] += 1
            try:
                entry["bytes"] += os.path.getsize(src)
                if copy_if_changed(src, os.path.join(dest, label, rel)):
                    entry["copied"] += 1
                else:
                    entry["unchanged"] += 1
            except OSError as e:
                report["errors"].append("%s: %s" % (src, e))
                rc = 1
        report["sources"].append(entry)
        report["files_copied"] += entry["copied"]
        report["files_unchanged"] += entry["unchanged"]
        report["source_bytes"] += entry["bytes"]

    _files, dest_bytes, newest = tree_stats(dest)
    report["dest_files"] = _files
    report["dest_bytes"] = dest_bytes
    report["newest_copy_age_seconds"] = int(time.time() - newest) if newest else None
    report["fresh"] = (newest > 0 and (time.time() - newest) <= args.max_age_seconds)

    tmp = os.path.join(dest, REPORT + TMP_SUFFIX)
    with open(tmp, "w") as f:
        json.dump(report, f, indent=1, sort_keys=True)
    os.replace(tmp, os.path.join(dest, REPORT))

    print("transcripts-to-drive: copied %d file(s), %d unchanged; source %d byte(s); newest copy %s; dest %s"
          % (report["files_copied"], report["files_unchanged"], report["source_bytes"],
             ("%ds old" % report["newest_copy_age_seconds"]) if report["newest_copy_age_seconds"] is not None else "none",
             dest))
    for line in report["errors"][:10]:
        print("  copy failed: %s" % line, file=sys.stderr)
    return rc


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
