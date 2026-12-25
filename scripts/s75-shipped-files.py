#!/usr/bin/env python3
"""s75-shipped-files.py: every file Skill 75 ever shipped, one hash per line.

The updater replaces an older Skill 75 on a client box and keeps what the client
added or changed. To tell an OLD SHIPPED file from a client's own file it needs to
know what was ever shipped. Two places say so, in the same form:
  - scripts/s75-shipped-files.txt: everything this repository carried up to NOTED_SINCE;
  - <skills>/.75-drama-song-ad-factory.x11-shipped on the box: every release after
    that, noted by install.sh and update-skills.sh when they install it.
So a later change to Skill 75 needs no new run of this script.

One line is the first 32 hex digits of sha256(<path in the skill> + newline +
<sha256 of the bytes>). Path AND bytes must match, so a client's copy of a shipped
file under a new name is still the client's. No path is written out, because old
paths may name people and this repository is public.

  python3 scripts/s75-shipped-files.py            add what the history of HEAD has
  python3 scripts/s75-shipped-files.py --check    exit 1 when the list is not whole
  python3 scripts/s75-shipped-files.py --note <release's skill folder> <note file>
                                                  on a box: add that release's files

Nothing is ever dropped from the list or from the note.
"""
import hashlib
import os
import subprocess
import sys
from pathlib import Path

SKILL = "75-drama-song-ad-factory"
NOTED_SINCE = "1badab1307d8768afb57e2be6ad0fd03a1b7d93b"  # main, 2026-12-25: the last one no box noted
REPO = Path(__file__).resolve().parent.parent
LIST = Path(__file__).resolve().parent / "s75-shipped-files.txt"


def git(*args, stdin=None):
    return subprocess.run(["git", "-C", str(REPO), *args], input=stdin, check=True,
                          stdout=subprocess.PIPE).stdout


def key(path, body):
    return hashlib.sha256(path + b"\n" + hashlib.sha256(body).hexdigest().encode()).hexdigest()[:32]


def read(listed):
    return set(listed.read_text().split()) if listed.exists() else set()


def write(listed, lines):
    """Whole or not at all: a full disk never leaves half a list."""
    new = listed.with_name(listed.name + ".new")
    new.write_text("\n".join(sorted(lines)) + "\n")
    os.replace(str(new), str(listed))


def history(ref):
    """{(path in the skill, blob)} for every version in the history of `ref`."""
    out, seen = git("log", "--full-history", "-m", "-z", "--raw", "--no-abbrev", "--no-renames",
                    "--format=", ref, "--", SKILL + "/").split(b"\0"), set()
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
    pairs, at, result = sorted(pairs), 0, set()
    out = git("cat-file", "--batch", stdin=b"".join(b + b"\n" for _p, b in pairs))
    for path, _blob in pairs:
        end = out.index(b"\n", at)
        size = int(out[at:end].split()[2])
        result.add(key(path, out[end + 1:end + 1 + size]))
        at = end + 2 + size
    return result


def note(release, noted):
    """Runs on the box: no git, only the unpacked release."""
    root, lines = os.fsencode(release), read(noted)
    for base, _dirs, files in os.walk(root):
        for name in files:
            full = os.path.join(base, name)
            if not os.path.islink(full):
                with open(full, "rb") as fh:
                    lines.add(key(os.path.relpath(full, root), fh.read()))
    write(noted, lines)


def main(argv):
    if argv[:1] == ["--note"]:
        note(argv[1], Path(argv[2]))
        return 0
    if git("rev-parse", "--is-shallow-repository").strip() == b"true":
        sys.exit("s75-shipped-files: this clone has no full history (git fetch --unshallow)")
    listed = read(LIST)
    if argv == ["--check"]:
        behind = keys(history(NOTED_SINCE)) - listed
        if behind:
            print("s75-shipped-files: %d shipped file version(s) are not in %s.\n"
                  "Run: python3 scripts/s75-shipped-files.py   and commit the list."
                  % (len(behind), LIST.name))
            return 1
        print("s75-shipped-files: whole (%d)" % len(listed))
        return 0
    if argv:
        sys.exit(__doc__)
    listed |= keys(history("HEAD"))
    write(LIST, listed)
    print("s75-shipped-files: %d file versions" % len(listed))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
