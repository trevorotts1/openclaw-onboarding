#!/usr/bin/env bash
# wfc-alias-pair-parity.sh — one real copy per SOP alias pair (Fable fix plan F-09).
#
# The SOP move keeps every file at its old path and records the new home in
# department-groups/<dept>/MOVE-MAP.json. After F-09 the move is a MOVE, not a
# COPY: for every alias pair the OLD path holds the one real file and the NEW
# path is a relative symlink to it (or the reverse for the documented
# exceptions below). This guard fails when both sides of a pair carry real
# bytes, because two real copies drift and the drift is silent.
#
# Exit 0: every alias pair has at most one real file. Exit 1: at least one pair
# has two. Exit 2: the guard cannot run (no MOVE-MAP, no git).
#
# The single named exception: .gitignore. Git opens an ignore file with
# O_NOFOLLOW, so a symlinked .gitignore is inert (its rules silently stop
# applying) and git warns on every status call. That one pair stays two real,
# byte-identical files and the byte-identity is asserted here instead.
#
# Usage: bash scripts/ci/fast-guards.d/wfc-alias-pair-parity.sh [repo-root]
set -uo pipefail

ROOT="${1:-$(git rev-parse --show-toplevel 2>/dev/null)}"
if [ -z "${ROOT:-}" ] || [ ! -d "$ROOT" ]; then
  echo "wfc-alias-pair-parity: not inside a git checkout (exit 2)" >&2
  exit 2
fi
cd "$ROOT" || exit 2

command -v git >/dev/null 2>&1 || { echo "wfc-alias-pair-parity: git missing (exit 2)" >&2; exit 2; }

# Real files = git modes 100644/100755 (a symlink is 120000, absent is unlisted).
# The listing is ~1 MB; Linux caps one environment string at 128 KB (execve
# E2BIG, "Argument list too long"), so hand it to Python as a file, not an env var.
MODES_FILE="$(mktemp)"
trap 'rm -f "$MODES_FILE"' EXIT
git ls-files -s -z -- '23-ai-workforce-blueprint' | tr '\0' '\n' > "$MODES_FILE"
if [ ! -s "$MODES_FILE" ]; then
  echo "wfc-alias-pair-parity: no tracked files under 23-ai-workforce-blueprint (exit 2)" >&2
  exit 2
fi

# The work is a walk over every MOVE-MAP plus hashing; Python is the stdlib
# tool that does it. It never writes.
MODES_FILE="$MODES_FILE" ROOT="$ROOT" python3 - <<'PY'
import hashlib
import json
import os
import sys

ROOT = os.environ["ROOT"]
modes = {}
with open(os.environ["MODES_FILE"], encoding="utf-8", errors="surrogateescape") as fh:
    for line in fh.read().splitlines():
        if not line.strip():
            continue
        meta, path = line.split("\t", 1)
        modes[path] = meta.split()[0]
REAL = {"100644", "100755"}

DG = os.path.join(ROOT, "23-ai-workforce-blueprint", "department-groups")
if not os.path.isdir(DG):
    print("wfc-alias-pair-parity: department-groups missing (exit 2)", file=sys.stderr)
    sys.exit(2)


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


pairs = 0
dual = []
exception_drift = []
for dept in sorted(os.listdir(DG)):
    mm = os.path.join(DG, dept, "MOVE-MAP.json")
    if not os.path.isfile(mm):
        continue
    with open(mm, encoding="utf-8") as fh:
        aliases = (json.load(fh).get("aliases") or {})
    for old, new in aliases.items():
        pairs += 1
        old_real = modes.get(old) in REAL
        new_real = modes.get(new) in REAL
        if not (old_real and new_real):
            continue
        if os.path.basename(new) == ".gitignore":
            # Named exception: git cannot read a symlinked ignore file.
            a, b = os.path.join(ROOT, old), os.path.join(ROOT, new)
            if os.path.isfile(a) and os.path.isfile(b) and sha256(a) == sha256(b):
                continue
            exception_drift.append(new)
            continue
        dual.append((old, new))

for old, new in dual:
    print("DUAL %s  <->  %s" % (old, new))
for new in exception_drift:
    print("EXCEPTION-DRIFT %s (.gitignore pair is two real files but the bytes differ)" % new)

if dual or exception_drift:
    print("wfc-alias-pair-parity: FAIL — %d pair(s) with two real files"
          % (len(dual) + len(exception_drift)))
    sys.exit(1)

print("wfc-alias-pair-parity: 0 pairs with two real files (%d alias pairs checked)"
      % pairs)
sys.exit(0)
PY
rc=$?
if [ "$rc" -ne 0 ] && [ "$rc" -ne 1 ]; then
  echo "wfc-alias-pair-parity: inner walk failed (exit $rc)" >&2
  exit 2
fi
exit "$rc"
