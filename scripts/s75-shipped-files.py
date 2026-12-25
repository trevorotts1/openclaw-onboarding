#!/usr/bin/env python3
"""s75-shipped-files.py: every file Skill 75 ever shipped, one hash per line.

The updater replaces an older Skill 75 on a client box and keeps what the client
added or changed. To tell an OLD SHIPPED file from a client's own file it needs to
know what this repository ever shipped: scripts/s75-shipped-files.txt. One line is
the first 32 hex digits of sha256(<path in the skill> + newline + <sha256 of the
bytes>). Path AND bytes must match, so a client's copy of a shipped file under a
new name is still the client's. No path is written out, because old paths may name
people and this repository is public.

  python3 scripts/s75-shipped-files.py            add what is missing
  python3 scripts/s75-shipped-files.py --check    exit 1 when the list is behind

--check wants every version main ever carried, except the files of this very
commit (the box compares those with the release itself). A change to Skill 75
therefore needs one run of this script; scripts/batch-prep.sh does it.
Nothing is ever dropped from the list.
"""
import hashlib
import subprocess
import sys
from pathlib import Path

SKILL = "75-drama-song-ad-factory"
REPO = Path(__file__).resolve().parent.parent
LIST = Path(__file__).resolve().parent / "s75-shipped-files.txt"


def git(*args, stdin=None):
    return subprocess.run(["git", "-C", str(REPO), *args], input=stdin, check=True,
                          stdout=subprocess.PIPE).stdout


def history(*flags):
    """{(path in the skill, blob)} for every version in the history of HEAD."""
    out, seen = git("log", *flags, "-m", "-z", "--raw", "--no-abbrev", "--no-renames",
                    "--format=", "HEAD", "--", SKILL + "/").split(b"\0"), set()
    fields = iter(f.lstrip(b"\n") for f in out)
    for meta in fields:
        if not meta.startswith(b":"):
            continue
        path = next(fields)[len(SKILL) + 1:]
        for blob in meta.split()[2:4]:
            if blob.strip(b"0"):
                seen.add((path, blob))
    return seen


def keys(pairs):
    """The list line of every (path, blob)."""
    pairs, out, at, result = sorted(pairs), b"", 0, set()
    if pairs:
        out = git("cat-file", "--batch", stdin=b"".join(b + b"\n" for _p, b in pairs))
    for path, _blob in pairs:
        end = out.index(b"\n", at)
        size = int(out[at:end].split()[2])
        body = out[end + 1:end + 1 + size]
        at = end + 2 + size
        digest = hashlib.sha256(body).hexdigest().encode()
        result.add(hashlib.sha256(path + b"\n" + digest).hexdigest()[:32])
    return result


def main(argv):
    if git("rev-parse", "--is-shallow-repository").strip() == b"true":
        sys.exit("s75-shipped-files: this clone has no full history (git fetch --unshallow)")
    listed = set(LIST.read_text().split()) if LIST.exists() else set()
    if "--check" in argv:
        now = set()
        for row in git("ls-tree", "-r", "-z", "HEAD", "--", SKILL + "/").split(b"\0"):
            if row:
                meta, path = row.split(b"\t", 1)
                now.add((path[len(SKILL) + 1:], meta.split()[2]))
        behind = keys(history("--first-parent") - now) - listed
        if behind:
            print("s75-shipped-files: %d shipped file version(s) are not in %s.\n"
                  "Run: python3 scripts/s75-shipped-files.py   and commit the list."
                  % (len(behind), LIST.name))
            return 1
        print("s75-shipped-files: current (%d)" % len(listed))
        return 0
    listed |= keys(history("--full-history"))
    LIST.write_text("\n".join(sorted(listed)) + "\n")
    print("s75-shipped-files: %d file versions" % len(listed))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
