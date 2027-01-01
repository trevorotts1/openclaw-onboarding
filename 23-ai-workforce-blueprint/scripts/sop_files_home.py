#!/usr/bin/env python3
"""Every procedure file on a box sits in its department's home, proven per file (WS12).

A departments tree may hold procedure files outside any department folder: a
half-moved tree, a ``general`` tree, a loose file at the top. This tool finds
them, moves them into their department's folder while leaving a link at the old
path, and proves every moved byte with a before and after manifest.

Modes (``--departments <tree>`` on one tree; omitted means every tree
``migrate-departments-to-ten.py --resolve`` prints):

    --check      (default) read-only plan. Prints ``WOULD MOVE <from> -> <to>``
                 per straggler, then
                 ``SOP-FILES: total=<n> in_home=<n> to_move=<n> unknown_home=<n>``
                 and exits 1 when ``to_move > 0`` or ``unknown_home > 0``.
    --apply      manifest before, move each straggler, leave a link at the old
                 path, manifest after, prove every before-hash exists after and
                 every heading count is unchanged, write
                 ``<tree>/.sop-files-move.receipt.json``. Any mismatch: undo
                 every move of this run and exit 2 ``refused``.
    --rollback   reverse EVERY run the receipt holds (the receipt is appended,
                 never replaced) and refuse while any receipt move still stands.
    --manifest   write ``<tree>/.sop-files-manifest.<stamp>.jsonl`` (or ``--out``).

A procedure file is a ``.md`` or ``.json`` whose bytes carry a ``^### SOP``
heading or whose name contains ``SOP``. A file reached through a link is listed
once, at its real path.

The department folders are the eleven naming-map ids plus every real top-level
folder that is not a shipped specialty -- a client's own custom department.
``in_home`` counts a file inside either. Owner procedures
(``owner-procedures.md``) and anything inside a custom department are never
moved. A file whose home cannot be decided from the shipped map is reported
``unknown_home`` and left exactly where it is -- never guessed. The owner may
answer for such a file in ``<tree>/.sop-files-home.json`` (file name to
department; the cross-department ``stewardship`` lane means ``STEWARDSHIP_HOME``):
only files it names are moved, and anything else stays ``unknown_home``.

Exit codes: 0 nothing to do / every move proved, 1 stragglers or unknown homes
remain, 2 refused (a precondition or a proof failed; every move of this run was
put back), 3 usage. Python 3 standard library only. Never deletes a file.
"""

import argparse
import csv
import gzip
import hashlib
import importlib.util
import json
import os
import re
import shutil
import sys
import time
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

SKILL_DIR = SCRIPT_DIR.parent
SOP_MAP_GZ = SKILL_DIR / "department-groups" / "_baseline" / "SOP-MAP.csv.gz"

SOP_HEADING = re.compile(rb"^### SOP.*$", re.M)
SOP_HEADING_COUNT = re.compile(rb"^### SOP", re.M)
RECEIPT_NAME = ".sop-files-move.receipt.json"
MANIFEST_PREFIX = ".sop-files-manifest."
STASH_PREFIX = ".sop-files-stash."
OWNER_PROCEDURE = "owner-procedures.md"
TEMP_LINK_SUFFIX = ".sop-files-home-link"
# Z10: the retired-memory carry store (P5 home's legacy names) is never a
# department, whichever spelling a box still carries at top level.
CARRY_STORE_NAMES = ("r1-carry", "r1-carry-orphan", ".r1-carry", ".r1-carry-orphan")
# ``general`` is a department in the table but its container folder is not a
# home for arbitrary files: a file under it is classified like a loose file.
GENERAL = "general"
# Stewardship is the library's cross-department lane; its home is leadership,
# the same rule sop_catalogs.py applies (the shipped map lists no home for it).
STEWARDSHIP = "stewardship"
STEWARDSHIP_HOME = "leadership-planning"
# N7: the owner's home map at the tree root -- file name to department (or the
# cross-department stewardship lane). It answers only for files the shipped
# map leaves unknown_home; a file it does not name is still never guessed.
HOME_MAP_NAME = ".sop-files-home.json"
HOME_MAP_MAX_BYTES = 1 << 20


# --------------------------------------------------------------------------
# file facts
# --------------------------------------------------------------------------

def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def heading_count(path):
    with open(path, "rb") as fh:
        return len(SOP_HEADING_COUNT.findall(fh.read()))


def is_procedure(path):
    """A .md/.json carrying a '### SOP' heading, or one whose name says SOP."""
    if path.suffix not in (".md", ".json"):
        return False
    if "SOP" in path.name.upper():
        return True
    try:
        with open(path, "rb") as fh:
            return bool(SOP_HEADING.search(fh.read()))
    except OSError:
        return False


def is_tool_artifact(name):
    return name in (RECEIPT_NAME, HOME_MAP_NAME) or name.startswith(MANIFEST_PREFIX) \
        or name.startswith(STASH_PREFIX) or name.endswith(TEMP_LINK_SUFFIX)


# --------------------------------------------------------------------------
# the shipped map
# --------------------------------------------------------------------------

class ShippedMap(object):
    """Specialty -> home department, from the naming map and the shipped SOP-MAP."""

    def __init__(self):
        self.department_ids = []
        self.specialty_home = {}
        self.by_hash = {}
        self.by_path = {}
        self._groups = None
        self._load_groups()
        self.specialty_home.setdefault(STEWARDSHIP, STEWARDSHIP_HOME)
        self._load_sop_map()

    def _load_groups(self):
        # The shared WS4 readers own the department list and the naming map. A
        # checker that cannot read them would call every folder custom and
        # report a clean tree (a false green), so a load failure is raised by
        # shipped_map(), never swallowed here.
        import department_groups
        import department_layout
        self._groups = department_groups
        self.groups = department_groups
        # Physical container ids: the eleven table ids minus general, whose
        # specialties all live elsewhere (PHYSICAL_HOME in department_groups).
        # department_layout drops an id only when every specialty lives
        # elsewhere, which is exactly the ten folders a box tree holds.
        self.department_ids = list(department_layout.physical_container_ids())
        if not self.department_ids:
            raise RuntimeError("department_layout returned no department ids")
        data = department_groups._groups_data().get("departments") or {}
        for dept_id, dept in data.items():
            for key in department_groups.LISTS:
                for name in (dept.get(key) or []):
                    self.specialty_home.setdefault(str(name), dept_id)
        # Physical homes win over table homes (general-task -> operations-delivery).
        for specialty, home in department_groups.PHYSICAL_HOME.items():
            self.specialty_home[specialty] = home

    def canonical(self, name):
        """A spelling-insensitive name: ``Presentations`` == ``presentations``."""
        if self._groups is not None:
            try:
                return self._groups.normalise_identity(name)
            except Exception:  # noqa: BLE001
                pass
        return str(name).strip().lower().replace("_", "-")

    def department_id(self, name):
        """The naming-map department id for a folder name, or None.

        ``Sales``, ``sales``, ``sales-dept`` and ``social_media`` all resolve.
        Used so a shipped specialty spelled with capitals is never mistaken for
        a client's own folder.
        """
        key = self.canonical(name)
        for dept_id in self.department_ids:
            if self.canonical(dept_id) == key:
                return dept_id
        return None

    def specialty_of(self, name):
        """The physical department a folder/file name (any client spelling) is a
        specialty of, or None. A department id itself is not a specialty."""
        if not isinstance(name, str) or not name:
            return None
        ident = self.groups.normalise_identity(name)
        if ident in self.department_ids or ident == "custom":
            return None
        home = self.groups.department_of(ident)
        if home == "custom":
            home = self.specialty_home.get(ident)
        return home if home in self.department_ids else None

    def _load_sop_map(self):
        if not SOP_MAP_GZ.is_file():
            return
        try:
            with gzip.open(str(SOP_MAP_GZ), "rt", encoding="utf-8", newline="") as fh:
                rows = list(csv.DictReader(fh))
        except (OSError, ValueError, csv.Error):
            return
        for row in rows:
            home = (row.get("home_department") or "").strip()
            if not home:
                continue
            specialty = (row.get("specialty") or "").strip()
            if specialty:
                self.specialty_home.setdefault(specialty, home)
            digest = (row.get("sha256") or "").strip()
            if digest:
                self.by_hash.setdefault(digest, set()).add(home)
            for key in ("path_before", "path_after"):
                rel = (row.get(key) or "").strip()
                if rel:
                    self.by_path.setdefault(rel, set()).add(home)

    def home_of(self, name):
        home = self.specialty_home.get(name)
        if home is not None:
            return home
        key = self.canonical(name)
        for specialty, specialty_home in self.specialty_home.items():
            if self.canonical(specialty) == key:
                return specialty_home
        return None

    def home_of_path(self, rel):
        """The one home a shipped map row gives this exact path, or None."""
        homes = self.by_path.get(rel)
        return next(iter(homes)) if homes and len(homes) == 1 else None

    def home_of_hash(self, digest):
        """The one home a shipped map row gives identical bytes, or None."""
        homes = self.by_hash.get(digest)
        return next(iter(homes)) if homes and len(homes) == 1 else None


_MAP = None


def shipped_map():
    global _MAP
    if _MAP is None:
        _MAP = ShippedMap()
    return _MAP


def owner_home_map(tree):
    """The owner's home map from ``<tree>/.sop-files-home.json``: {key: home}.

    ``key`` is a file name (a tree-relative path wins when both are present)
    and the value a department id -- or the cross-department ``stewardship``
    lane, whose home is ``STEWARDSHIP_HOME``. Only entries that resolve to a
    real department id are kept. A missing, symlinked, oversized or malformed
    map is no map at all; a value naming no department is reported and ignored.
    """
    path = os.path.join(str(tree), HOME_MAP_NAME)
    try:
        if os.path.islink(path) or not os.path.isfile(path):
            return {}
        if os.path.getsize(path) > HOME_MAP_MAX_BYTES:
            print("HOME-MAP warning: %s is larger than %d bytes; ignored"
                  % (HOME_MAP_NAME, HOME_MAP_MAX_BYTES), file=sys.stderr)
            return {}
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError) as exc:
        print("HOME-MAP warning: %s unreadable (%s); ignored" % (HOME_MAP_NAME, exc),
              file=sys.stderr)
        return {}
    if not isinstance(data, dict):
        print("HOME-MAP warning: %s must be a JSON object of file name to department; ignored"
              % HOME_MAP_NAME, file=sys.stderr)
        return {}
    smap = shipped_map()
    out = {}
    for key, value in data.items():
        if not isinstance(key, str) or not isinstance(value, str) \
                or not key.strip() or not value.strip():
            print("HOME-MAP warning: ignored entry %r: %r (file name and department must be strings)"
                  % (key, value), file=sys.stderr)
            continue
        if smap.canonical(value.strip()) == STEWARDSHIP:
            out[key.strip()] = STEWARDSHIP_HOME
            continue
        dept = smap.department_id(value.strip())
        if dept:
            out[key.strip()] = dept
            continue
        print("HOME-MAP warning: ignored entry %r: %r is not a department"
              % (key, value), file=sys.stderr)
    return out


def owner_home(home_map, rel):
    """The owner's home for a file the shipped map cannot place, or None.

    Matches the exact tree-relative path first, then the file name. The map is
    the owner's own word: nothing is inferred beyond the entry it names.
    """
    if rel in home_map:
        return home_map[rel]
    return home_map.get(rel.rsplit("/", 1)[-1])


# --------------------------------------------------------------------------
# the tree
# --------------------------------------------------------------------------

def is_within(path, root):
    try:
        Path(path).resolve().relative_to(Path(root).resolve())
        return True
    except (ValueError, OSError):
        return False


def real_children(tree):
    """Real (non-link) top-level directories of the tree, sorted by name."""
    try:
        entries = sorted(Path(tree).iterdir(), key=lambda p: p.name)
    except OSError:
        return []
    return [e for e in entries if e.is_dir() and not e.is_symlink()]


def department_folders(tree):
    """(standard, custom) real top-level folders that ARE a department.

    Standard: a folder named exactly one of the physical container ids
    (department_layout.physical_container_ids(): the ten folders; general
    has none, its specialties live elsewhere). Custom: custom, or a real
    folder that is neither a container id nor a shipped specialty in any
    client spelling (Presentations, sales-dept, social_media): a
    client's own department, never moved. A folder whose name is a shipped
    specialty is neither: it is the home of straggler files. A real
    general/ is neither either: whatever is inside it is judged file by
    file, and only general/<General specialty>/ counts as home (classify).

    Z10: the top-level retired-memory carry store is neither. Counting it as
    a custom department made an owner's carry folder look like a client
    department (and held its files out of the shipped homes' accounting).

    Never cached across a mutation: the caller reads this before and after it
    moves a file into a new department folder.
    """
    smap = shipped_map()
    ids = set(smap.department_ids)
    standard, custom = set(), set()
    for child in real_children(tree):
        name = child.name
        if name.lower() in CARRY_STORE_NAMES:
            continue  # retired-memory carry store, never a department
        if name in ids:
            standard.add(name)
        elif name == "general" or smap.specialty_of(name) is not None:
            continue
        else:
            custom.add(name)
    return standard, custom


def walk_files(tree):
    """(real_path, tree-relative real path) for every file, once per real path."""
    tree = Path(tree)
    root = tree.resolve()
    seen = {}
    for dirpath, dirnames, filenames in os.walk(str(tree), followlinks=True):
        dirnames[:] = sorted(d for d in dirnames if not is_tool_artifact(d) and d.lower() not in CARRY_STORE_NAMES)  # Z10 D3: carry store owned by converter drain, never read/moved here
        for name in sorted(filenames):
            if is_tool_artifact(name):
                continue
            raw = Path(dirpath) / name
            try:
                real = raw.resolve()
            except OSError:
                continue
            if not real.is_file() or not is_within(real, root):
                continue  # a link leaving the tree is never read
            if real in seen:
                continue
            seen[real] = os.path.relpath(str(real), str(root)).replace(os.sep, "/")
    return sorted((str(real), rel) for real, rel in seen.items())


def _name_home(smap, filename):
    """The shipped specialty's department named by a file name, or None.

    The first hyphen token that is a shipped specialty decides
    (presentations-deck.md); the sop prefix is never a specialty.
    """
    stem = filename.rsplit(".", 1)[0].lower().replace("_", "-")
    for token in stem.split("-"):
        if token and token != "sop":
            home = smap.specialty_of(token)
            if home:
                return home
    return None


def classify(tree, real, rel):
    """('in_home'|'custom'|'to_move'|'unknown', home department or None).

    in_home means the file's home IS its container: inside a department
    folder whose own specialty the file is. A file of another department's
    specialty inside this folder is a straggler like any other. Under
    general/ only general/<a General specialty>/... is home; anything else
    there falls through to the unknown rule, never suppressed (main F2).
    Home answers are physical container ids: a general specialty whose
    PHYSICAL_HOME is operations-delivery homes there, never in a general
    folder that does not exist.
    """
    parts = rel.split("/")
    if any(seg.lower() in CARRY_STORE_NAMES for seg in parts[:-1]):
        return "custom", None  # Z10 D3/D4: inside a carry store; converter owns it
    standard, custom = department_folders(tree)
    smap = shipped_map()
    if len(parts) > 1 and parts[0] in custom:
        return "custom", parts[0]
    if parts[-1] == OWNER_PROCEDURE:
        return "custom", None  # owner procedures are never moved
    if len(parts) > 1 and parts[0] in standard:
        for segment in reversed(parts[1:-1]):
            home = smap.specialty_of(segment)
            if home and home != parts[0]:
                return "to_move", home
        home = _name_home(smap, parts[-1])
        if home and home != parts[0]:
            return "to_move", home
        return "in_home", parts[0]
    if len(parts) > 2 and parts[0] == GENERAL:
        home = smap.specialty_of(parts[1])
        if home is not None and home == GENERAL:
            return "in_home", GENERAL
    # 1. a shipped specialty folder on the way down (any client spelling)
    for segment in reversed(parts[:-1]):
        home = smap.specialty_of(segment)
        if home:
            return "to_move", home
    # 1b. a file loose elsewhere under general/ is not suppressed: it falls
    # through to the unknown rule (main F2).
    if len(parts) > 1 and parts[0] == GENERAL:
        return "unknown", None
    # 2. a loose file named after a shipped specialty
    if len(parts) == 1:
        home = smap.specialty_of(parts[0].rsplit(".", 1)[0])
        if home:
            return "to_move", home
    # 3. a shipped map row planned at exactly this path
    home = smap.home_of_path(rel)
    if home in smap.department_ids:
        return "to_move", home
    # 4. a shipped map row holding exactly these bytes
    try:
        home = smap.home_of_hash(sha256_file(real))
    except OSError:
        home = None
    if home in smap.department_ids:
        return "to_move", home
    return "unknown", None


def plan(tree):
    """[(rel, state, home)] for every procedure file, in rel-path order.

    H10: a straggler whose target already holds byte-identical content is
    already home. The old path stays a real file beside its identical twin;
    apply refuses nothing and moves nothing for it. (A real file is kept,
    never replaced by a link -- the link path is only for a genuine move.)
    """
    rows = []
    home_map = owner_home_map(tree)
    for real, rel in walk_files(tree):
        if not is_procedure(Path(real)):
            continue
        state, home = classify(tree, real, rel)
        if state == "unknown":
            # N7: only a file the owner's home map names leaves unknown_home.
            home = owner_home(home_map, rel)
            if home:
                state = "to_move"
        if state == "to_move":
            dst = os.path.join(str(tree), target_rel(rel, home))
            try:
                if os.path.islink(dst) and os.path.realpath(dst) == os.path.realpath(real):
                    # The move already stands: the home path links here.
                    state = "in_home"
                elif os.path.isfile(dst) and not os.path.islink(dst) \
                        and sha256_file(real) == sha256_file(dst):
                    state = "in_home"
            except OSError:
                pass
        rows.append((rel, state, home))
    return rows


def target_rel(rel, home):
    """Where a straggler belongs: <department>/<its own tree-relative path>.

    A file already inside the wrong department folder keeps its path below that
    folder, so sales-partnerships/x/y.md becomes creative-media/x/y.md.
    """
    parts = rel.split("/")
    if len(parts) > 1 and parts[0] in _ten_ids():
        rel = "/".join(parts[1:])
    return home + "/" + rel


def _ten_ids():
    return set(shipped_map().department_ids)


# --------------------------------------------------------------------------
# the shipped-skills placement rule (the guard's third check)
# --------------------------------------------------------------------------

# The same shipped scopes sop_inventory.py walks for this repository.
SHIPPED_SCOPES = (
    "23-ai-workforce-blueprint/templates/role-library",
    "23-ai-workforce-blueprint/master-orchestrator-dept",
    "23-ai-workforce-blueprint/suggested-roles",
    "universal-sops",
    "42-personal-assistant-library",
    "22-book-to-persona-coaching-leadership-system/personas",
)


def misplaced_shipped_procedures(repo_root):
    """Every shipped procedure file whose real path is not under department-groups/<id>/.

    The rule the fast guard asserts: a file reached through a link is counted
    once, at its real path. Returns (checked, [repo-relative offending paths]).
    """
    repo_root = Path(repo_root)
    dg = repo_root / "23-ai-workforce-blueprint" / "department-groups"
    ids = sorted(name for name in os.listdir(str(dg))
                 if (dg / name).is_dir() and not name.startswith("_"))
    prefixes = [os.path.realpath(str(dg / name)) + os.sep for name in ids]
    seen = set()
    checked = 0
    outside = []
    for scope in SHIPPED_SCOPES:
        base = repo_root / scope
        if not base.is_dir():
            continue
        for dirpath, dirnames, filenames in os.walk(str(base), followlinks=True):
            dirnames.sort()
            for name in sorted(filenames):
                path = os.path.join(dirpath, name)
                real = os.path.realpath(path)
                if real in seen:
                    continue
                seen.add(real)
                if not os.path.isfile(path) or not is_procedure(Path(real)):
                    continue
                checked += 1
                if not any(real.startswith(prefix) for prefix in prefixes):
                    outside.append(os.path.relpath(path, str(repo_root)).replace(os.sep, "/"))
    return checked, outside


# --------------------------------------------------------------------------
# manifest
# --------------------------------------------------------------------------

def manifest_rows(tree):
    """One row per .md/.json file under the tree, at its real path."""
    out = []
    for real, rel in walk_files(tree):
        if not rel.endswith((".md", ".json")):
            continue
        try:
            out.append({
                "path": rel,
                "sha256": sha256_file(real),
                "bytes": os.path.getsize(real),
                "sop_headings": heading_count(real),
            })
        except OSError:
            out.append({"path": rel, "sha256": None, "bytes": None, "sop_headings": None})
    return out


def stamp():
    """A unique stamp per run: two runs in one second must not share a file."""
    return time.strftime("%Y%m%dT%H%M%S", time.gmtime()) + "%06d" % (int(time.time() * 1e6) % 1000000)


def write_manifest(tree, out_path=None):
    rows = manifest_rows(tree)
    path = out_path or os.path.join(str(tree), MANIFEST_PREFIX + stamp() + ".jsonl")
    parent = os.path.dirname(os.path.abspath(path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True, ensure_ascii=False) + "\n")
    return path, len(rows)


def read_manifest(path):
    with open(path, encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


def write_json(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(obj, fh, indent=2, sort_keys=True, ensure_ascii=False)
        fh.write("\n")
    os.replace(tmp, path)


# --------------------------------------------------------------------------
# moves
# --------------------------------------------------------------------------

def _move_with_link(src, dst):
    """Move src to dst and leave a relative link at src.

    The link is staged under a temp name first, so an interrupted or failed move
    never replaces the real file with a link.
    """
    link_dir = os.path.dirname(src)
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    relative = os.path.relpath(dst, link_dir)
    pending = src + TEMP_LINK_SUFFIX
    if os.path.islink(pending) or os.path.exists(pending):
        raise OSError("stale staging link at %s" % pending)
    os.symlink(relative, pending)
    try:
        shutil.move(src, dst)
    except OSError:
        if os.path.islink(pending):
            os.unlink(pending)
        raise
    os.replace(pending, src)


def _discard_stash(stash_root):
    shutil.rmtree(stash_root, ignore_errors=True)


def _discard_manifest(path):
    """Remove this run's own before-manifest after a refusal (its proof is spent)."""
    try:
        os.remove(path)
    except OSError:
        pass


def _stash_dir(tree, stamp_value):
    return os.path.join(str(tree), STASH_PREFIX + stamp_value)


def _stash_file(stash_root, rel, src):
    """Copy src's bytes under the stash root at rel; return the stash path."""
    path = os.path.join(stash_root, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    shutil.copy2(src, path)
    return path


def _restore_row(tree, row, heal=False):
    """Put one moved file back. Returns a problem string, or None.

    Never overwrites a real file a worker created at the old path while the run
    was in flight (review finding): that file is kept and the original bytes are
    restored beside it as ``<path>.restored``.

    ``heal=True`` (the refusal path inside this run): a file whose bytes changed
    after its move is restored from the stash, so the original bytes exist
    again. ``heal=False`` (rollback): changed bytes are reported and left; a
    rollback never overwrites a change a person made after the run.
    """
    src = os.path.join(tree, row["path_before"])
    dst = os.path.join(tree, row["path_after"])
    stash = row.get("stash")
    problem = None
    if os.path.islink(src):
        os.unlink(src)
    if os.path.isfile(dst) and not os.path.islink(dst):
        os.makedirs(os.path.dirname(src), exist_ok=True)
        if os.path.exists(src):
            if stash and os.path.isfile(stash):
                problem = ("KEPT BOTH %s (a file appeared at the old path; the moved "
                           "file is restored as %s.restored)" % (row["path_before"], row["path_before"]))
                shutil.copy2(stash, src + ".restored")
                if not os.path.lexists(src + ".sop-files-restored"):
                    shutil.copy2(stash, src + ".sop-files-restored")
                os.unlink(dst)
            else:
                problem = "BLOCKED %s (a real file already sits there)" % row["path_before"]
                return problem
        elif heal:
            shutil.move(dst, src)
            _restore_exact_bytes(row, src, stash)
        elif row.get("sha256") and sha256_file(dst) != row["sha256"]:
            problem = "BYTES %s (changed after the run; left as it is)" % row["path_after"]
            return problem
        else:
            shutil.move(dst, src)
    elif os.path.isfile(src):
        if heal:
            if stash and os.path.isfile(stash) and row.get("sha256") \
                    and sha256_file(src) != row["sha256"]:
                _restore_exact_bytes(row, src, stash)
        elif row.get("sha256") and sha256_file(src) != row["sha256"]:
            problem = "BYTES %s (changed after the run; left as it is)" % row["path_before"]
            return problem
    else:
        problem = "MISSING %s" % row["path_after"]
    if problem is None and row.get("sha256") and os.path.isfile(src) \
            and not os.path.islink(src) and sha256_file(src) != row["sha256"]:
        problem = "BYTES %s (original bytes are in the stash)" % row["path_before"]
    return problem


def _restore_exact_bytes(row, src, stash):
    """When the old path's bytes differ from the pre-run hash, put the stashed
    bytes back and keep the changed copy under the stash's ``changed/``."""
    if not (stash and os.path.isfile(stash) and row.get("sha256")):
        return
    if os.path.isfile(src) and not os.path.islink(src) and sha256_file(src) == row["sha256"]:
        return
    if os.path.isfile(src):
        changed = os.path.join(os.path.dirname(stash) or ".", "changed", row["path_before"])
        os.makedirs(os.path.dirname(changed), exist_ok=True)
        shutil.copy2(src, changed)
    os.makedirs(os.path.dirname(src), exist_ok=True)
    shutil.copy2(stash, src)


def _undo(tree, done):
    """Put every move of this run back, newest first. Never raises."""
    for row in reversed(done):
        try:
            problem = _restore_row(tree, row, heal=True)
        except OSError as exc:
            print("UNDO FAILED %s: %s" % (row["path_before"], exc), file=sys.stderr)
            continue
        if problem and not problem.startswith("BYTES"):
            print("UNDO %s" % problem, file=sys.stderr)


# --------------------------------------------------------------------------
# modes
# --------------------------------------------------------------------------

def do_placement(repo_root):
    """Every shipped procedure file's real path is under a department folder."""
    checked, outside = misplaced_shipped_procedures(repo_root)
    for path in outside:
        print("OUTSIDE-DEPARTMENT-GROUPS %s" % path)
    print("SOP-FILES-PLACEMENT: checked=%d outside=%d" % (checked, len(outside)))
    if outside or checked == 0:
        # Zero checked is not a pass: a walk that found nothing proved nothing.
        return 1
    return 0


def do_manifest(tree, out_path=None):
    path, count = write_manifest(tree, out_path)
    print("MANIFEST %s files=%d" % (path, count))
    return 0


def resolve_trees(args):
    if args.departments:
        return [args.departments]
    spec = importlib.util.spec_from_file_location(
        "sop_files_home_migrate", str(SCRIPT_DIR / "migrate-departments-to-ten.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    trees, _searched = mod.resolve_departments_trees()
    return [row["path"] for row in trees]


def do_check(tree):
    total = in_home = to_move = unknown = 0
    for rel, state, home in plan(tree):
        total += 1
        if state in ("in_home", "custom"):
            in_home += 1
        elif state == "to_move":
            to_move += 1
            print("WOULD MOVE %s -> %s" % (rel, target_rel(rel, home)))
        else:
            unknown += 1
            print("UNKNOWN-HOME %s" % rel)
    print("SOP-FILES: total=%d in_home=%d to_move=%d unknown_home=%d"
          % (total, in_home, to_move, unknown))
    return 1 if (to_move > 0 or unknown > 0) else 0


def do_apply(tree):
    tree = str(tree)
    before_rows = manifest_rows(tree)
    before = {row["path"]: row for row in before_rows}

    moves, unknown = [], []
    for rel, state, home in plan(tree):
        if state == "to_move":
            moves.append((rel, target_rel(rel, home)))
        elif state == "unknown":
            unknown.append(rel)

    # Every precondition is checked before any move, so a refusal moves nothing.
    for rel, target in moves:
        src = os.path.join(tree, rel)
        dst = os.path.join(tree, target)
        if os.path.islink(src):
            print("REFUSED %s is already a link" % rel, file=sys.stderr)
            return 2
        if os.path.basename(rel) == OWNER_PROCEDURE:
            print("REFUSED owner procedure %s" % rel, file=sys.stderr)
            return 2
        if os.path.exists(dst) or os.path.islink(dst):
            # H10 safety net: the home path already links here, or holds
            # identical bytes -- either way there is nothing to move.
            try:
                if os.path.islink(dst) and os.path.realpath(dst) == os.path.realpath(src):
                    continue
                if os.path.isfile(dst) and not os.path.islink(dst) \
                        and sha256_file(src) == sha256_file(dst):
                    continue
            except OSError:
                pass
            print("REFUSED target already exists: %s -> %s" % (rel, target), file=sys.stderr)
            return 2

    if not moves:
        print("SOP-FILES-APPLY: moved=0 unknown_home=%d" % len(unknown))
        for rel in unknown:
            print("UNKNOWN-HOME %s" % rel)
        return 1 if unknown else 0

    manifest_before, _ = write_manifest(tree)
    run_stamp = stamp()
    stash_root = _stash_dir(tree, run_stamp)
    done = []
    try:
        for rel, target in moves:
            src = os.path.join(tree, rel)
            stash = _stash_file(stash_root, rel, src)
            _move_with_link(src, os.path.join(tree, target))
            done.append({"path_before": rel, "path_after": target,
                         "sha256": before[rel]["sha256"],
                         "sop_headings": before[rel]["sop_headings"],
                         "stash": stash})
    except OSError as exc:
        _undo(tree, done)
        _discard_manifest(manifest_before)
        _discard_stash(stash_root)
        print("SOP-FILES-APPLY: refused moved=%d put back: %s" % (len(done), exc), file=sys.stderr)
        return 2

    problems = []
    for row in done:
        src = os.path.join(tree, row["path_before"])
        dst = os.path.join(tree, row["path_after"])
        if not os.path.isfile(dst) or os.path.islink(dst):
            problems.append("MISSING %s" % row["path_after"])
            continue
        if not os.path.islink(src):
            problems.append("NO LINK %s" % row["path_before"])
            continue
        if os.path.realpath(src) != os.path.realpath(dst):
            problems.append("LINK TARGET %s" % row["path_before"])
            continue
        if row["sha256"] and sha256_file(dst) != row["sha256"]:
            problems.append("BYTES %s" % row["path_after"])
            continue
        if heading_count(dst) != row["sop_headings"]:
            problems.append("HEADINGS %s (before %s after %s)"
                            % (row["path_after"], row["sop_headings"], heading_count(dst)))
    after_hashes = set()
    for row in manifest_rows(tree):
        if row["sha256"]:
            after_hashes.add(row["sha256"])
    for rel, row in before.items():
        if row["sha256"] and row["sha256"] not in after_hashes:
            problems.append("LOST %s (its bytes are gone from the tree)" % rel)

    if problems:
        _undo(tree, done)
        _discard_manifest(manifest_before)
        _discard_stash(stash_root)
        print("SOP-FILES-APPLY: refused moved=%d put back" % len(done), file=sys.stderr)
        for line in problems:
            print("MISMATCH " + line, file=sys.stderr)
        return 2

    # The receipt is APPENDED, never replaced: rollback must undo every move of
    # every run on this tree, not only the last one (review finding).
    receipt_path = os.path.join(tree, RECEIPT_NAME)
    runs = []
    if os.path.lexists(receipt_path):
        try:
            with open(receipt_path, encoding="utf-8") as fh:
                old = json.load(fh)
            if isinstance(old.get("runs"), list) and old["runs"]:
                # Union receipt (runs list): keep every run whose moves still
                # stand; carried rows keep their own run manifest proof.
                runs = list(old["runs"])
            elif old.get("moved"):
                # Flat receipt (the other fix round): keep its rows as run 1,
                # with its one before-manifest as the proof.
                runs = [{"applied_at": old.get("applied_at"), "moved": old["moved"],
                         "manifest_before": old.get("manifest_before"),
                         "unknown_home": old.get("unknown_home") or []}]
            carried = []
            for run in runs:
                kept = []
                for row in run.get("moved") or []:
                    src = os.path.join(tree, row["path_before"])
                    dst = os.path.join(tree, row["path_after"])
                    if os.path.islink(src) and os.path.isfile(dst) and not os.path.islink(dst):
                        kept.append(row)
                if kept:
                    run = dict(run, moved=kept)
                    carried.append(run)
            seen_before = {row["path_before"] for row in done}
            deduped = []
            for run in reversed(carried):
                kept = []
                for row in reversed(run.get("moved") or []):
                    if row["path_before"] in seen_before:
                        continue
                    seen_before.add(row["path_before"])
                    kept.append(row)
                deduped.append(dict(run, moved=list(reversed(kept))))
            runs = list(reversed(deduped))
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            # Never overwrite a receipt we cannot read: its moves could be lost.
            _undo(tree, done)
            _discard_manifest(manifest_before)
            _discard_stash(stash_root)
            print("SOP-FILES-APPLY: refused, the existing receipt is unreadable (%s); " "moves put back" % exc, file=sys.stderr)
            return 2
    runs.append({"applied_at": run_stamp, "manifest_before": manifest_before,
                 "moved": done, "unknown_home": unknown})
    receipt = {
        "tool": "sop_files_home.py",
        "tree": tree,
        "runs": runs,
        "moved": [row for run in runs for row in run.get("moved") or []],
        "unknown_home": unknown,
    }
    write_json(receipt_path, receipt)
    os.makedirs(stash_root, exist_ok=True)
    print("SOP-FILES-APPLY: moved=%d unknown_home=%d receipt=%s"
          % (len(done), len(unknown), os.path.join(tree, RECEIPT_NAME)))
    for row in done:
        print("MOVED %s -> %s" % (row["path_before"], row["path_after"]))
    for rel in unknown:
        print("UNKNOWN-HOME %s" % rel)
    return 1 if unknown else 0


def do_rollback(tree):
    tree = str(tree)
    receipt_path = os.path.join(tree, RECEIPT_NAME)
    if not os.path.isfile(receipt_path):
        print("ROLLBACK refused: no receipt at %s" % receipt_path, file=sys.stderr)
        return 2
    with open(receipt_path, encoding="utf-8") as fh:
        receipt = json.load(fh)
    # Every run the receipt holds, newest run first, each newest move first:
    # rollback undoes every move on this tree, not only the last run (finding).
    rows = list(receipt.get("moved") or [])
    problems = []
    restored = []
    for row in reversed(rows):
        try:
            problem = _restore_row(tree, row, heal=False)
        except OSError as exc:
            problems.append("UNDO %s: %s" % (row["path_before"], exc))
            continue
        if problem:
            problems.append(problem)
            continue
        restored.append(row)
    # Prove the before manifest of the OLDEST run: undoing every run on this
    # tree returns it to the state before the first move. A missing manifest is a
    # refusal, never silently skipped (review note).
    runs = receipt.get("runs") or []
    manifest = (runs[0].get("manifest_before") if runs else receipt.get("manifest_before"))
    proved_one = False
    if manifest:
        if not os.path.isfile(manifest):
            problems.append("MANIFEST GONE %s" % manifest)
        else:
            proved_one = True
            for row in read_manifest(manifest):
                path = os.path.join(tree, row["path"])
                if not os.path.isfile(path):
                    problems.append("MANIFEST MISSING %s" % row["path"])
                elif row.get("sha256") and sha256_file(path) != row["sha256"]:
                    problems.append("MANIFEST BYTES %s" % row["path"])
    if not proved_one and rows:
        problems.append("MANIFEST UNPROVEN (no before manifest left to prove)")
    for row in rows:
        if os.path.islink(os.path.join(tree, row["path_before"])):
            problems.append("STILL MOVED %s (this move of the receipt still stands)"
                            % row["path_before"])
    if problems:
        print("ROLLBACK refused restored=%d" % len(restored), file=sys.stderr)
        for line in problems:
            print("MISMATCH " + line, file=sys.stderr)
        return 2
    print("ROLLBACK restored=%d" % len(restored))
    for row in reversed(restored):
        print("RESTORED %s" % row["path_before"])
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="read-only plan (default)")
    mode.add_argument("--apply", action="store_true", help="move, prove, write the receipt")
    mode.add_argument("--rollback", action="store_true", help="reverse the receipt")
    mode.add_argument("--manifest", action="store_true", help="write the per-file manifest")
    mode.add_argument("--placement-check", action="store_true",
                      help="every shipped procedure file's real path is under a department folder "
                           "(the fast guard's third check; takes --repo)")
    ap.add_argument("--departments", help="one departments tree (default: every resolved tree)")
    ap.add_argument("--repo", help="the checkout --placement-check reads (default: .. of this script)")
    ap.add_argument("--out", help="manifest output path (--manifest only)")
    args = ap.parse_args(argv)

    if args.out and not args.manifest:
        ap.error("--out is only valid with --manifest")

    if args.placement_check:
        repo = args.repo or str(SKILL_DIR.parent)
        if not os.path.isdir(os.path.join(repo, "23-ai-workforce-blueprint", "department-groups")):
            print("sop_files_home: no department-groups under %s" % repo, file=sys.stderr)
            return 3
        return do_placement(repo)

    try:
        trees = resolve_trees(args)
    except Exception as exc:  # noqa: BLE001 - an unreadable resolver is a usage failure
        print("sop_files_home: cannot resolve departments trees: %s" % exc, file=sys.stderr)
        return 3
    if not trees:
        print("sop_files_home: no departments tree found", file=sys.stderr)
        return 3

    try:
        if not (args.manifest or args.rollback):
            shipped_map()
    except Exception as exc:  # noqa: BLE001 - a checker that cannot see departments must not report clean
        print("sop_files_home: refused, cannot read the department naming map: %s" % exc,
              file=sys.stderr)
        return 2

    rc = 0
    for tree in trees:
        if not os.path.isdir(tree):
            print("sop_files_home: not a directory: %s" % tree, file=sys.stderr)
            rc = max(rc, 3)
            continue
        print("TREE %s" % tree)
        if args.manifest:
            this = do_manifest(tree, args.out)
        elif args.rollback:
            this = do_rollback(tree)
        elif args.apply:
            this = do_apply(tree)
        else:
            this = do_check(tree)
        if this == 2:
            return 2  # refused outranks work-remains outranks clean
        rc = max(rc, this)
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
