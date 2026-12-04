#!/usr/bin/env python3
"""One reader for a client's departments folder, in every layout.

Before the consolidation a box holds ``departments/<specialty>/``. After it a
box holds ``departments/<department>/<specialty>/`` and every old
``departments/<specialty>`` is a relative symbolic link to the new folder. A
box being migrated holds both, plus a link per already-moved specialty.

``iter_specialties(departments_dir)`` yields ``(department, specialty,
real_path)`` for all three shapes:

* a department folder is never yielded as a specialty;
* a symbolic link is never yielded twice (the resolved real folder is the key);
* ``real_path`` is the resolved folder the specialty's files actually live in,
  so a caller can open it without caring which layout the box is in.

Command line, for shell scripts::

    department_layout.py --list [DEPARTMENTS_DIR]   # TSV: department, specialty, real_path
    department_layout.py --json [DEPARTMENTS_DIR]   # [{"department", "specialty", "real_path"}]

The department mapping is ``department-groups.json`` beside this skill (the same
single source ``department_groups.py`` uses); an unknown specialty reports the
department ``custom``, exactly as ``department_groups.department_of`` does.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import department_groups  # noqa: E402

_IDS = None


def department_ids():
    """The ten department ids, sorted; empty when the naming map is absent."""
    global _IDS
    if _IDS is None:
        try:
            data = json.loads(department_groups.OUTPUT.read_text(encoding="utf-8"))
            _IDS = tuple(sorted((data.get("departments") or {}).keys()))
        except (OSError, ValueError):
            _IDS = ()
    return _IDS


def department_of(identity):
    return department_groups.department_of(identity)


def iter_specialties(departments_dir):
    """Yield (department, specialty, real_path) for every specialty folder."""
    root = Path(departments_dir)
    if not root.is_dir():
        return
    ids = set(department_ids())
    seen = set()
    rows = []

    def emit(department, specialty, target):
        key = str(target)
        if key in seen:
            return
        seen.add(key)
        rows.append((department, specialty, target))

    for entry in sorted(root.iterdir(), key=lambda p: p.name):
        if entry.is_symlink():
            target = entry.resolve()
            if target.is_dir():
                emit(department_of(entry.name), entry.name, target)
            continue
        if not entry.is_dir():
            continue
        if entry.name in ids:
            for child in sorted(entry.iterdir(), key=lambda p: p.name):
                if child.is_dir():  # follows a link to a real folder
                    emit(entry.name, child.name, child.resolve())
            continue
        emit(department_of(entry.name), entry.name, entry.resolve())

    return iter(sorted(rows))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("departments_dir", nargs="?", default="departments",
                        help="the client's departments folder (default: ./departments)")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--list", action="store_true", help="one TSV line per specialty")
    group.add_argument("--json", action="store_true", help="JSON array of specialties")
    args = parser.parse_args(argv)

    root = Path(args.departments_dir)
    if not root.is_dir():
        print("department_layout: not a directory: %s" % root, file=sys.stderr)
        return 1

    rows = [(department, specialty, str(real))
            for department, specialty, real in iter_specialties(root)]
    if args.json:
        print(json.dumps([{"department": d, "specialty": s, "real_path": p}
                          for d, s, p in rows], indent=2))
    else:
        for department, specialty, real in rows:
            print("%s\t%s\t%s" % (department, specialty, real))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
