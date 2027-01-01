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
import re
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import department_groups  # noqa: E402

department_of = department_groups.department_of

_IDS = None
CONTAINER_MARKER = ".department-container"


def _known_specialty_names():
    """Every specialty name the naming map knows (empty when it cannot be read)."""
    try:
        data = json.loads(department_groups.OUTPUT.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return frozenset()
    names = set()
    for dept in (data.get("departments") or {}).values():
        if isinstance(dept, dict):
            for key in department_groups.LISTS:
                names.update(str(n) for n in (dept.get(key) or []))
    return frozenset(names)


def is_department_container(path):
    """True when ``path`` is a department CONTAINER, not a client folder.

    F-02 (I-04): a client may name a top-level folder ``customer-success`` and
    keep ``customer-success/01-lead`` inside it. That is a client folder, not the
    ten-department layout. A folder is a container only when it carries the
    marker file the migration writes, or holds at least one folder that resolves
    to that very department — resolved through ``department_of`` so an alias
    such as ``billing`` inside ``finance-legal`` still proves a container.
    """
    path = Path(path)
    if not path.is_dir():
        return False
    if (path / CONTAINER_MARKER).is_file():
        return True
    try:
        children = [child for child in path.iterdir() if child.is_dir()]
    except OSError:
        return False
    if not children:
        # An empty ten-id folder says nothing either way; the long-standing
        # contract is to skip it rather than invent a specialty for it.
        return True
    return any(department_of(child.name) == path.name for child in children)


_ROLE_PREFIX = re.compile(r"^\d{2}-")


def is_role_folder(path, name=None):
    """True when ``path`` is a ROLE folder (``00-director-of-x``, ``35-infographic-checklist``).

    A role folder is never a specialty: its children (``SOP/``, ``media/``) are
    its own content, not roles, and the role itself is not a specialty. ``name``
    overrides the folder name for a link whose own name is the role slug.
    A director folder always counts; any other ``NN-`` folder counts once it
    holds the role's own IDENTITY.md or how-to.md, so a client's custom
    specialty that merely starts with digits is not swallowed.
    """
    path = Path(path)
    name = name or path.name
    if not _ROLE_PREFIX.match(name):
        return False
    if "director-of" in name:
        return True
    return (path / "IDENTITY.md").is_file() or (path / "how-to.md").is_file()


def is_memory_substrate(path, name=None):
    """True when ``path`` is the per-agent OpenClaw memory-core substrate.

    After consolidation a department container IS the agent workspace, and
    memory-core dreaming writes ``memory/.dreams`` and ``memory/dreaming``
    inside it. That folder is machine-written agent data, never a department or
    specialty (counted, it drifted the board join 12/13/12 on 2026-12-31).
    """
    path = Path(path)
    if (name or path.name) != "memory":
        return False
    try:
        return any((path / sub).is_dir() for sub in (".dreams", "dreaming"))
    except OSError:
        return False


def department_ids():
    """The department ids in the naming map, sorted (ELEVEN: ``general`` is a table
    department but has no folder of its own); raises when no naming map can be read.
    Use ``physical_container_ids()`` for the ten folders that exist on disk."""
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


def physical_container_ids():
    """The ten department ids that exist as folders on a box, sorted.

    ``general`` is in the table, but every one of its specialties is homed
    elsewhere by ``department_groups.PHYSICAL_HOME`` (general-task lives under
    operations-delivery), so it never has a container folder. A department id is
    dropped only when it lists specialties and every one of them lives elsewhere.
    """
    data = json.loads(department_groups.OUTPUT.read_text(encoding="utf-8"))
    out = []
    for dep in department_ids():
        entry = (data.get("departments") or {}).get(dep) or {}
        names = [str(n) for key in department_groups.LISTS for n in (entry.get(key) or [])]
        if names and all(department_groups.PHYSICAL_HOME.get(n, dep) != dep for n in names):
            continue
        out.append(dep)
    return tuple(out)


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
    # Z30/B3: a specialty yields ONE row. General's general-task link and its
    # physical folder both remap to operations-delivery, so they land on one
    # key; the surviving real path is the canonical home (see rank below),
    # not whichever link walk order offered first.

    def offer(department, specialty, target):
        # F-01: a client's own folder is yielded under its real name, never as a
        # department container called "custom" -- ("custom", "custom") is not a
        # specialty and must never be emitted.
        if department == "custom" and specialty == "custom":
            return
        # Z30/B3: the row names the PHYSICAL department, so the General link and
        # the real folder land on ONE key whichever is walked first.
        department = department_groups.PHYSICAL_HOME.get(specialty, department)
        real = target.resolve()
        key = (department, specialty)
        if (department, specialty, real) in seen:
            return
        seen.add((department, specialty, real))
        canonical = (root / department / specialty).resolve()

        def rank(path):
            return (1 if path == canonical else 0, _depth(root, path))

        previous = rows.get(key)
        if previous is None or rank(real) > rank(previous):
            rows[key] = real

    for entry in sorted(root.iterdir(), key=lambda p: p.name):
        if entry.name.startswith("."):
            continue  # H5: dot folders are never specialties (box .openclaw/tmp)
        # F-02: a ten-id folder is a CONTAINER only when it really is one. A
        # client folder that merely shares a department's name is a specialty
        # (custom), never a container whose children are read as specialties.
        if entry.name in ids and entry.is_dir() and is_department_container(entry):
            for child in sorted(entry.iterdir(), key=lambda p: p.name):
                if child.name.startswith(".") or child.name in ("r1-carry", "r1-carry-orphan", ".r1-carry", ".r1-carry-orphan"):
                    continue  # H5: dot folders are never specialties; carry store neither
                if child.is_dir():  # follows a link to a real folder
                    if is_role_folder(child, child.name):
                        continue  # a role folder is never a specialty
                    if is_memory_substrate(child, child.name):
                        continue  # memory-core substrate, never a specialty
                    offer(entry.name, child.name, child)
            continue
        if entry.name in ids and entry.is_dir():
            # F-02: named like a department but NOT a container — a client's own
            # folder. It is a custom specialty, never a container of specialties.
            offer("custom", entry.name, entry)
            continue
        if entry.name in ("r1-carry", "r1-carry-orphan", ".r1-carry", ".r1-carry-orphan"):
            continue  # legacy carry alias link, never a specialty
        if entry.is_symlink():
            if entry.is_dir():
                if is_role_folder(entry.resolve(), entry.name):
                    continue  # compat link to a role folder, not a specialty
                if is_memory_substrate(entry.resolve(), entry.name):
                    continue  # a compat link to a container's memory substrate
                offer(department_of(entry.name), entry.name, entry)
            continue
        if not entry.is_dir():
            continue
        if is_memory_substrate(entry):
            continue  # top-level memory-core substrate, never a specialty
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
