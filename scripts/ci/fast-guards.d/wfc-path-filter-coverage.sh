#!/usr/bin/env bash
# wfc-path-filter-coverage.sh — every guard's path filter follows the SOP files home.
#
# The consolidation moved SOP content under
# 23-ai-workforce-blueprint/department-groups/<dept>/..., but the old homes
# (templates/role-library, universal-sops, _archive, 22-book-to-persona...,
# 75-drama-song-ad-factory, 42-personal-assistant-library) still resolve through
# ALIASES.json, and every guard filter still names the OLD path only. A filter that
# names only the old path is blind the moment a change lands at the new path: the
# guard that grades the file does not run for the PR that changes it.
#
# The rule: for every path entry that names an old SOP home, the SAME filter list
# (same file, same event, same key) must also carry the department-groups
# counterpart. The old entry is never removed — both stay.
#
# Scans the same two file sets the fold governs:
#   scripts/ci/fast-guards.json      (every guard entry, both events)
#   .github/workflows/*.yml          (paths lists under `on:`)
#
# Exit 0: every old-home path entry has a counterpart beside it.
# Exit 1: at least one does not.
# Exit 2: the guard cannot run (no repo, no registry, an unparseable filter).
#
# Usage: bash scripts/ci/fast-guards.d/wfc-path-filter-coverage.sh [repo-root]
set -uo pipefail

ROOT="${1:-${GITHUB_WORKSPACE:-$(git rev-parse --show-toplevel 2>/dev/null)}}"
if [ -z "${ROOT:-}" ] || [ ! -d "$ROOT" ]; then
  echo "wfc-path-filter-coverage: not inside a git checkout (exit 2)" >&2
  exit 2
fi
cd "$ROOT" || exit 2
[ -f scripts/ci/fast-guards.json ] || { echo "wfc-path-filter-coverage: scripts/ci/fast-guards.json missing (exit 2)" >&2; exit 2; }
command -v python3 >/dev/null 2>&1 || { echo "wfc-path-filter-coverage: python3 missing (exit 2)" >&2; exit 2; }

ROOT="$ROOT" python3 - <<'PY'
import json
import os
import re
import sys

ROOT = os.environ["ROOT"]
DG = "23-ai-workforce-blueprint/department-groups/"
OLD_ROOTS = (
    "23-ai-workforce-blueprint/templates/role-library",
    "universal-sops",
    "_archive",
    "22-book-to-persona-coaching-leadership-system",
    "75-drama-song-ad-factory",
    "42-personal-assistant-library",
)


def is_old(p):
    return any(p == r or p.startswith(r + "/") for r in OLD_ROOTS)


def covered(counterpart, old):
    """Does a department-groups entry cover the old entry? (dept already stripped)"""
    if counterpart == old:
        return True
    if counterpart == "**":
        return True
    if counterpart.endswith("/**") and old.startswith(counterpart[:-2]):
        return True
    return False


def strip_dept(p):
    """'<DG><dept>/rest' -> 'rest'. None when p is not a department-groups path."""
    if not p.startswith(DG):
        return None
    rest = p[len(DG):]
    if "/" not in rest:
        return None
    return rest.split("/", 1)[1]


violations = []
files_scanned = 0
entries_checked = 0


def check(label, entries):
    """entries: [(event, key, value)] for ONE file. Each (event,key) is one list."""
    global entries_checked
    lists = {}
    for ev, key, v in entries:
        lists.setdefault((ev, key), []).append(v)
    for (ev, key), values in lists.items():
        counterparts = [c for c in (strip_dept(v) for v in values) if c is not None]
        for v in values:
            if not is_old(v):
                continue
            entries_checked += 1
            if not any(covered(c, v) for c in counterparts):
                violations.append(f"{label} [{ev}/{key}] {v}")


# ---- scripts/ci/fast-guards.json ----
reg_path = os.path.join(ROOT, "scripts/ci/fast-guards.json")
try:
    guards = json.load(open(reg_path))
except Exception as e:  # noqa: BLE001 - any parse failure is "cannot run"
    print(f"wfc-path-filter-coverage: cannot parse {reg_path}: {e} (exit 2)", file=sys.stderr)
    sys.exit(2)
files_scanned += 1
for g in guards:
    entries = []
    for ev, cfg in g.get("events", {}).items():
        for key in ("paths", "paths-ignore"):
            for p in (cfg.get(key) or []):
                entries.append((ev, key, str(p)))
    check(f"scripts/ci/fast-guards.json:{g.get('name')}", entries)

# ---- .github/workflows/*.yml ----
WF = os.path.join(ROOT, ".github/workflows")
if not os.path.isdir(WF):
    print("wfc-path-filter-coverage: .github/workflows missing (exit 2)", file=sys.stderr)
    sys.exit(2)


def parse_on_paths(name, text):
    """[(event, key, value)] for paths lists under `on:`. Exit 2 on inline lists."""
    lines = text.split("\n")
    if "on:" not in lines:
        return []
    i = lines.index("on:") + 1
    out = []
    base = None
    event = key = None
    inlist = False
    while i < len(lines):
        l = lines[i]
        if l and not l.startswith(" "):
            break
        indent = len(l) - len(l.lstrip(" "))
        if base is None and l.strip():
            base = indent
        m = re.match(r"^(\s*)([A-Za-z_][\w-]*):\s*$", l)
        if m and indent <= base:
            event, key, inlist = m.group(2), None, False
            i += 1
            continue
        m = re.match(r"^(\s*)(paths|paths-ignore):\s*(\S.*)$", l)
        if m:
            print(f"wfc-path-filter-coverage: {name}: inline {m.group(2)}: list is not supported; "
                  f"write it as block entries (exit 2)", file=sys.stderr)
            sys.exit(2)
        m = re.match(r"^(\s*)(paths|paths-ignore):\s*$", l)
        if m and indent > (base or 0):
            key, inlist = m.group(2), True
            i += 1
            continue
        m = re.match(r"^(\s*)-\s+(.*)$", l)
        if inlist and m:
            out.append((event, key, m.group(2).strip().strip("\"'")))
            i += 1
            continue
        if key and indent <= (base or 0):
            key, inlist = None, False
        i += 1
    return out


for name in sorted(os.listdir(WF)):
    if not name.endswith(".yml"):
        continue
    files_scanned += 1
    text = open(os.path.join(WF, name), encoding="utf-8").read()
    check(f".github/workflows/{name}", parse_on_paths(name, text))

if violations:
    print(f"wfc-path-filter-coverage: {len(violations)} old-home filter(s) with no "
          f"department-groups counterpart beside them")
    for v in violations:
        print(f"  MISSING-COUNTERPART {v}")
    print(f"Add \"{DG}*/<old path>\" to the same list; never remove the old entry.")
    sys.exit(1)

print(f"wfc-path-filter-coverage: {files_scanned} files, {entries_checked} old-home filter entries, "
      f"0 missing counterparts")
print("PASS every old-home path filter carries its department-groups counterpart")
PY
