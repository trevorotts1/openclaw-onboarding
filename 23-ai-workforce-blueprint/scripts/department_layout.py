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
* one specialty yields one row: if an interrupted move left both the stale old
  folder and the real new one, the new-layout folder wins;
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
import os
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import department_groups  # noqa: E402

department_of = department_groups.department_of

_IDS = None


def department_ids():
    """The ten department ids, sorted; raises when no naming map can be read."""
    global _IDS
    if _IDS is None:
        try:
            data = json.loads(department_groups.OUTPUT.read_text(encoding="utf-8"))
            ids = (data.get("departments") or {}).keys()
        except OSError:
            ids = [json.loads(path.read_text(encoding="utf-8"))["id"]
                   for path in sorted(department_groups.FRAGMENTS_DIR.glob("*.json"))]
        _IDS = tuple(sorted(ids))
        if not _IDS:
            raise RuntimeError("department naming map is empty: %s" % department_groups.OUTPUT)
    return _IDS


def _depth(root, real):
    """Segments under root; a target outside root ranks below any inside one."""
    try:
        return len(real.relative_to(root).parts)
    except ValueError:
        return -1


def iter_specialties(departments_dir):
    """Yield (department, specialty, real_path) for every specialty folder."""
    root = Path(departments_dir).resolve()
    if not root.is_dir():
        return
    ids = set(department_ids())
    rows = {}   # (department, specialty) -> real path; new layout wins
    seen = set()  # (department, specialty, real) emitted once

    def offer(department, specialty, target):
        # F-01: a client's own folder is yielded under its real name, never as a
        # department container called "custom" -- ("custom", "custom") is not a
        # specialty and must never be emitted.
        if department == "custom" and specialty == "custom":
            return
        real = target.resolve()
        key = (department, specialty)
        if (department, specialty, real) in seen:
            return
        seen.add((department, specialty, real))
        previous = rows.get(key)
        if previous is None or _depth(root, real) > _depth(root, previous):
            rows[key] = real

    for entry in sorted(root.iterdir(), key=lambda p: p.name):
        # A department container is a container whether it is a folder or a link.
        if entry.name in ids and entry.is_dir():
            for child in sorted(entry.iterdir(), key=lambda p: p.name):
                if child.is_dir():  # follows a link to a real folder
                    offer(entry.name, child.name, child)
            continue
        if entry.is_symlink():
            if entry.is_dir():
                offer(department_of(entry.name), entry.name, entry)
            continue
        if not entry.is_dir():
            continue
        offer(department_of(entry.name), entry.name, entry)

    return iter(sorted((department, specialty, real)
                       for (department, specialty), real in rows.items()))


def new_specialty_path(departments_dir, specialty):
    """The real folder a specialty lives in under the ten-department layout.

    ``departments/<department>/<specialty>``; an unknown specialty reports
    department ``custom``, the same fallback ``department_of`` uses.
    """
    return Path(departments_dir) / department_of(specialty) / specialty


def ensure_specialty_dirs(departments_dir, specialty):
    """Create the new-layout folder plus the old-path relative link; return it.

    A real old-path folder is MOVED into the new layout and replaced by the
    relative link, the same move ``migrate-departments-to-ten.py`` makes — a
    build must never leave two real folders for one specialty (the stale old
    one is what kept a retired department on disk). A half-migrated tree merges
    only the entries the new folder lacks, so the new layout always wins and a
    re-run never clobbers a tree. Only a specialty whose department differs
    from its own name gets a link; a department container is never linked to
    itself.
    """
    root = Path(departments_dir)
    department = department_of(specialty)
    if department == "custom":
        # F-01: a custom department is the client's own thing and stays exactly
        # where it is. Never invent a ``custom/`` container and never move it.
        return root / specialty
    new = root / department / specialty
    old = root / specialty
    if department == specialty:
        new.mkdir(parents=True, exist_ok=True)
        return new
    linked = old.is_symlink()
    if not linked and not old.exists():
        linked = True  # nothing to move: the old path is the link to create
    if not linked and old.is_dir():
        if not new.exists():
            try:
                new.parent.mkdir(parents=True, exist_ok=True)
                os.rename(old, new)
                linked = True
            except OSError:
                pass
        else:
            for child in sorted(old.iterdir()):
                target = new / child.name
                if target.exists() or target.is_symlink():
                    continue
                try:
                    os.rename(child, target)
                except OSError:
                    pass
            try:
                if not any(old.iterdir()):
                    old.rmdir()
                    linked = True
            except OSError:
                pass
    new.mkdir(parents=True, exist_ok=True)
    if linked:
        try:
            old.symlink_to(os.path.relpath(new, root), target_is_directory=True)
        except OSError:
            pass
    return new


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
