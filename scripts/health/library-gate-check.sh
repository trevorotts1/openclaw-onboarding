#!/usr/bin/env bash
# library-gate-check.sh -- does THIS box meet the library standard? Read-only.
#
# A box passes only when ALL of these hold (each prints its own verdict line):
#   placeholder-files  0 role playbooks / SOP files that are empty, thin or still
#                      installer placeholder text
#   placeholder-files-custom  ANY placeholder stub (placeholder text, the
#                      gate's own detection) is a named WARNING (every file
#                      listed), never a failure -- in any department, shipped
#                      or custom, marked or unmarked (canary round 3 F4,
#                      Trevor decision 2026-12-11; supersedes the C6/R5
#                      mark preconditions, which still FAILed a client's 11
#                      unmarked how-to stubs). Thin, empty, missing and
#                      unreadable playbooks are not placeholder text and
#                      still FAIL under placeholder-files.
#   directors          every department has a director (the AI CEO department's
#                      director is the AI CEO). A client's OWN department (its
#                      top-level name is not in the shipped set, read from
#                      department-groups.json; an unreadable map makes nothing
#                      custom) is exempt: a missing director or a thin file in
#                      it is a named WARNING, never a failure (F2). A thin copy
#                      of one of OUR roles stays a FAIL, and its message names
#                      the refresh queue that did not replace it.
#   user-md-links      0 broken USER.md symlinks under the departments tree
#   general-task       the general-task catch-all department is present with a real
#                      playbook (runs scripts/health/general-task-check.sh next to
#                      this file; if that script is missing the item FAILS -- a gate
#                      that cannot run its own check never reads as a pass)
# Missing yearly revenue goal is a WARNING, never a failure:
#   revenue-goal       company-config.json carries yearlyRevenueGoal
#
# Reuses the verify-library-gate.sh / qc-completeness.sh logic (same placeholder
# signatures, same 3072-byte playbook floor, same live-departments-tree rule as
# 23-ai-workforce-blueprint/scripts/_qc_paths.py, same .bak-dir and role-folder
# definitions). It deliberately does NOT call verify-library-gate.sh: that script
# writes the build-state file and can send the owner a welcome message on a pass.
# A health check must change nothing. This one writes nothing and sends nothing.
#
# Exit: 0 = pass (warnings allowed)  1 = at least one item failed
#       2 = bad usage               5 = cannot tell (no departments tree / no python3 /
#                                       general-task check could not give a verdict)
#       "cannot tell" is never a pass; a failed item (1) wins over cannot-tell (5).
#
# Usage: library-gate-check.sh [--departments-dir DIR] [--workspace DIR]
#                              [--company-config FILE]
set -uo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
export GT_CHECK="$HERE/general-task-check.sh"
export LGC_HERE="$HERE"

PY="${WORKFORCE_PYTHON:-$(command -v python3 || true)}"
if [ -z "$PY" ] || ! "$PY" -c 'import sys' >/dev/null 2>&1; then
  echo "[library-gate-check] UNDETERMINED: python3 not usable -- cannot check (exit 5)" >&2
  exit 5
fi

exec "$PY" - "$@" <<'PYEOF'
import argparse, json, os, re, subprocess, sys
from pathlib import Path

MIN_BYTES = 3072   # = LIBRARY_MIN_BYTES in qc-completeness.sh / HOW_TO_MIN_BYTES in verify-wiring.sh
HEAD = 600         # role playbooks: placeholder text counts only in the first 600 bytes, as in
                   # fill-pending-howtos.is_pending (a real playbook may QUOTE a stub phrase as doctrine)
WHOLE = 262144     # SOP files: whole-file check, as in qc-completeness.sop_is_substantive
# Same signatures as qc-completeness.sh (STUB_PATTERN, PLACEHOLDER_STEP),
# fill-pending-howtos.py (PENDING markers + routing notice).
SIG = re.compile(
    r"PENDING\W{0,4}FILL FROM LIBRARY"
    r"|how-to\.md \(stub\)"
    r"|to be personalized based on research"
    r"|\[\s*step\s+\d+\s*[-–—]\s*to be personalized"
    r"|\[ROUTED\W{1,6}WORK HANDLED BY GENERAL-TASK\]",
    re.IGNORECASE)
BAK = re.compile(r"\.(bak|backup)(\b|[-._]|$)", re.IGNORECASE)   # backup snapshot dirs are not departments
NONROLE = {"sops", "_sops", "scripts", "memory", "roles", "identity-archive", "runs"}  # "roles" holds flat role files; identity-archive: preserved prior identities, not a live role; runs: the Presentations scheduler runtime folder (same set as general-task-check.sh)
ARCHIVED = re.compile(r"\.doctor-archived(\.|$)", re.IGNORECASE)   # <name>.doctor-archived.<id>: a preserved copy, not a live role
MERGE_COPY = re.compile(r"\.from-.+\.md$", re.IGNORECASE)         # SOUL.from-<dept>-*.md: converter merge copy, not a playbook
ROLE_PREFIX = re.compile(r"^\d+-")                               # 00-director-of-<department>, 35-infographic-checklist
# devils-advocate/ and intake/ are NOT roles for the installer (create_role_workspaces.py SKIP_NAMES),
# the repair (repair-placeholder-sops.py NOT_ROLES / CONTAINERS) or verify-wiring.sh
# (NON_ROLE_DIR_NAMES), so the gate does not demand a how-to.md in them either. They are still
# checked: any how-to.md they hold must not be placeholder text, and devils-advocate/'s real content
# files (SOP.md and the DMAIC SOP files) get the same placeholder test AND the size floor, unless a real
# devils-advocate-<x> / devils-advocate--<x> role folder beside it carries the playbook (then the flat
# folder is a legacy duplicate: Jun 2026 stubs that no repair refills, Christy Staples).
SIDE = {"devils-advocate", "intake"}
FLOORED_SIDE = {"devils-advocate"}   # whose flat content files also get the 3072-byte floor (see above)
SOPDIRS = {"sops", "_sops", "sop"}
# An old department merge left folders named roles--from-<old-department>. Like roles/, each is a
# CONTAINER of flat role documents (<role>.md) beside the old department's scaffold files, never one
# role: it has no how-to.md of its own and must not be scored as a role folder. Every role document
# inside is still checked (placeholder text AND the size floor), and its SOP/ subfolder is still walked.
ROLES_FROM = re.compile(r"^roles--from-.+", re.IGNORECASE)
CORE = {"AGENTS.md", "TOOLS.md", "USER.md", "IDENTITY.md", "SOUL.md", "MEMORY.md", "HEARTBEAT.md", "DREAMS.md", "ROSTER.md"}
DIRECTOR = re.compile(r"director|head-of|chief-.+-officer|ai-ceo", re.IGNORECASE)
SHOW = 15
CUSTOM_WARN_SHOW = 50   # marked-stub warnings: name every file (a client's 6), never truncate quietly

ap = argparse.ArgumentParser(prog="library-gate-check.sh")
ap.add_argument("--departments-dir")
ap.add_argument("--workspace")
ap.add_argument("--company-config")
args = ap.parse_args()


def head_text(p, n=HEAD):
    with open(str(p), "rb") as f:
        return f.read(n).decode("utf-8", "ignore")


def bad_reason(p, floor, whole=False):
    """Why this file is not a real playbook, or None. floor=True adds the 3072-byte minimum."""
    try:
        size = p.stat().st_size
        txt = head_text(p, WHOLE if whole else HEAD)
    except OSError:
        return "unreadable"
    if size == 0 or not txt.strip():
        return "empty"
    if SIG.search(txt):
        return "placeholder text"
    if floor and size < MIN_BYTES:
        return "thin (%d bytes)" % size
    return None


# ---- locate the departments tree: ONE shared resolver (scripts/health/departments_tree.py) ----
# The updater front door runs the placeholder repair with no arguments; the repair imports the SAME
# file, so it always works on the tree this gate checks.
oc = Path("/data/.openclaw")
try:
    import importlib.util as _ilu
    _spec = _ilu.spec_from_file_location("departments_tree", os.path.join(os.environ.get("LGC_HERE", ""), "departments_tree.py"))
    _dt = _ilu.module_from_spec(_spec)
    _spec.loader.exec_module(_dt)
    _where = _dt.resolve(workspace=args.workspace, departments_dir=args.departments_dir)
except Exception as e:   # a gate that cannot find its tree rule must say so, never guess a second one
    print("[library-gate-check] UNDETERMINED: departments_tree.py not usable (%s) -- cannot check (exit 5)" % type(e).__name__, file=sys.stderr)
    sys.exit(5)
ws = _where["workspace"]
company_root = _where["company_root"]
dd = _where["departments_dir"]

# ---- the departments, in EVERY layout (FR5, a client roll 2026-12-06) ----
# After the ten-department consolidation a box holds departments/<department>/<specialty>/
# and every old departments/<specialty> is a symbolic link to the new folder (see
# 23-ai-workforce-blueprint/scripts/department_layout.py). Walking the top level naively
# counted every specialty TWICE (once through its link, once inside the container) and
# scored each specialty inside a container as a ROLE of the container ("missing
# how-to.md"). On a client's box that was 121 of the 245 reported files. Now:
#   * one folder is examined once: the key is its resolved real path;
#   * a container's specialty children are departments of their own, never its roles;
#   * the container's own role folders (00-director-of-<department>/...) stay its roles.
# A flat (pre-consolidation) box walks exactly as before.
def _load_layout_map():
    """{specialty-or-alias: department id} plus '__ids__' and '__known__' sets from
    department-groups.json, or {'__ids__': set(), '__known__': set()} if unreadable.
    '__ids__' is every shipped department id; '__known__' is every shipped id,
    specialty, industry, library_only and compatibility name (all normalised).
    An empty known set means the map could not be read: nothing may be called
    custom then, because that would turn every shipped stub into a warning."""
    here = os.environ.get("LGC_HERE", "")
    override = os.environ.get("WORKFORCE_DEPARTMENT_GROUPS")
    cands = [override] if override is not None else []   # set => ONLY that file ("none" = no map)
    if here and override is None:
        cands.append(os.path.join(here, "..", "..", "23-ai-workforce-blueprint", "department-groups.json"))
    if override is None:
        cands += [str(oc / "skills" / "23-ai-workforce-blueprint" / "department-groups.json"),
                  str(Path.home() / ".openclaw" / "skills" / "23-ai-workforce-blueprint" / "department-groups.json")]
    for c in cands:
        if not c or not os.path.isfile(c):
            continue
        try:
            data = json.loads(Path(c).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        out = {}
        known = set()
        for dep_id, dep in (data.get("departments") or {}).items():
            if not isinstance(dep, dict):
                continue
            out[dep_id] = dep_id
            known.add(_normalise(dep_id))
            for key in ("specialties", "industry", "library_only", "compatibility"):
                for n in dep.get(key) or []:
                    out.setdefault(str(n), dep_id)
                    known.add(_normalise(str(n)))
        for alias, target in (data.get("aliases") or {}).items():
            if target in out:
                out.setdefault(alias, out[target])
                known.add(_normalise(str(alias)))
        out["__ids__"] = set(out.keys()) - {"__ids__", "__known__"}
        out["__known__"] = known
        return out
    return {"__ids__": set(), "__known__": set()}


def _normalise(name):
    """department_groups.normalise_identity: case/'_'/'dept-' spelling insensitive."""
    s = str(name).strip().lower().replace("_", "-")
    if s.endswith("-dept"):
        s = s[:-len("-dept")]
    if s.startswith("dept-"):
        s = s[len("dept-"):]
    return s


_KNOWN_LAYOUT = _load_layout_map()


def _visible(p):
    return not p.name.startswith((".", "_")) and not BAK.search(p.name)


def _is_roles_container(r):
    return r.is_dir() and _visible(r) and bool(ROLES_FROM.match(r.name))


def _is_side_dir(r):
    return r.is_dir() and _visible(r) and r.name.lower() in SIDE


def _is_runtime_media_dir(r):
    """media/ holding an inbound/ folder is the runtime's staging area for received files (a client's
    leadership-planning/master-orchestrator/media), not a role. An old installer bug gave it
    a role scaffold; create_role_workspaces.py never augments it now. Same test as
    repair-placeholder-sops.py is_runtime_media_dir."""
    return r.name.lower() == "media" and (r / "inbound").is_dir()


def _is_own_sop_dir(r):
    """A SOP/ folder directly inside a role folder (00-director-of-<department>/SOP) holds that role's own
    procedures; it is never a role of its own. An old installer bug gave such folders a role scaffold
    (IDENTITY.md, how-to.md ...), which made the director look like a container of roles. A SOP/ folder
    anywhere else can be a real role (publishing-studio/SOP is the SOP-Writer) and is still scored as one."""
    return r.name.lower() == "sop" and bool(ROLE_PREFIX.match(r.parent.name))


def _has_live_twin(r, match):
    """A sibling LIVE role folder (not archived/hidden/backup; gated itself) whose name matches and
    whose how-to.md is non-empty."""
    try:
        return any(s != r and match(s.name.lower()) and (s / "how-to.md").is_file()
                   and (s / "how-to.md").stat().st_size > 0 and _is_role_dir(s) for s in r.parent.iterdir())
    except OSError:
        return False


def _is_covered_legacy(r):
    """A legacy flat role folder with no how-to.md of its own, beside the real role folder
    <name>--<dept> (or <dept>--<name>) that has one: the real role covers it (Brandy Adamson,
    Lyric). A real role with no twin still needs its own how-to.md."""
    if (r / "how-to.md").is_file():
        return False
    n = r.name.lower()
    return _has_live_twin(r, lambda sn: sn.startswith(n + "--") or sn.endswith("--" + n))


def _is_role_dir(r):
    return r.is_dir() and _visible(r) and r.name.lower() not in NONROLE and r.name.lower() not in SIDE \
        and not ARCHIVED.search(r.name) and not _is_covered_legacy(r) \
        and not _is_runtime_media_dir(r) and not _is_own_sop_dir(r) \
        and not ROLES_FROM.match(r.name) \
        and ((r / "how-to.md").is_file() or (r / "IDENTITY.md").is_file())


def _real(p):
    try:
        return p.resolve()
    except (OSError, RuntimeError):
        return p


# Z10: a top-level REAL r1-carry/ (or orphan/dot variant) is the retired-memory
# carry store, never a department. It was only skipped as a child and as a
# link, so a real one demanded a director and made the box fail (ZH-010).
# A client folder that merely shares the prefix (r1-carry-projects) is kept.
CARRY_STORE_NAMES = ("r1-carry", "r1-carry-orphan", ".r1-carry", ".r1-carry-orphan")


def department_folders(root):
    """[(label, real_path, specialty_child_names)] -- one row per real folder."""
    layout = _load_layout_map()
    top = [e for e in sorted(root.iterdir()) if _visible(e) and e.is_dir()
           and e.name.lower() not in CARRY_STORE_NAMES]
    link_targets = {_real(e) for e in top if e.is_symlink()}

    def specialty_child(container, child):
        if child.name.lower() in ("r1-carry", "r1-carry-orphan", ".r1-carry", ".r1-carry-orphan"):
            return False  # legacy carry store, never a specialty department
        if child.name.lower() == "memory":
            return False  # runtime memory store under creative-media, never a specialty department
        if _is_runtime_media_dir(child):
            return False  # OpenClaw runtime media/inbound drop-off (e.g. technology-automation/media), never a department
        if layout.get(child.name) == container.name and child.name != container.name:
            return True
        # no naming map: a linked child that holds role folders is a specialty, while a
        # linked role folder (00-director-of-<department>) holds none and stays a role.
        return _real(child) in link_targets and any(_is_role_dir(g) for g in child.iterdir())

    rows, seen, covered = [], set(), set()
    for e in top:
        if e.is_symlink():
            continue
        if e.name.lower() == "memory":
            continue  # runtime memory store (dreaming/…), not a department: never demands a director
        if _is_runtime_media_dir(e):
            continue  # a real top-level runtime media/inbound drop-off
        kids = [c for c in sorted(e.iterdir()) if c.is_dir() and _visible(c)]
        spec = [c for c in kids if specialty_child(e, c)] \
            if ((e / ".department-container").is_file() or kids) else []
        real = _real(e)
        if real in seen:
            continue
        seen.add(real)
        rows.append((e.name, real, {c.name for c in spec}))
        covered.update(_real(c) for c in kids if c not in spec)   # the container's role folders
        for c in spec:
            cr = _real(c)
            if cr not in seen:
                seen.add(cr)
                rows.append(("%s/%s" % (e.name, c.name), cr, set()))
    for e in top:
        if not e.is_symlink():
            continue
        if e.name.lower() == "memory":
            continue  # melody alias of the runtime memory store above
        real = _real(e)
        # an alias of a folder already examined (a specialty, or a container's role folder)
        if real in seen or real in covered or not real.is_dir():
            continue
        if _is_runtime_media_dir(real):
            continue  # alias (departments/media) of a runtime media/inbound drop-off, wherever it sits
        seen.add(real)
        rows.append((e.name, real, set()))
    return rows


depts = []
if dd.is_dir():
    depts = department_folders(dd)
dd_real = _real(dd)


def rel(p):
    try:
        return str(Path(p).relative_to(dd_real))
    except ValueError:
        return str(p)


if not depts:
    print("[library-gate-check] UNDETERMINED: no departments found under %s -- cannot check (exit 5)" % dd, file=sys.stderr)
    sys.exit(5)

# ---- 1. placeholder files + 2. directors ----
files = {}          # path -> reason (None = fine); one entry per file examined
residue = []        # other dept-level .md files (ROSTER.md ...) still carrying placeholder text
no_director = []
custom_no_director = []   # a client's own department with no director: WARN, never FAIL (F2)
empty_depts = []   # no role folders at all: repair-directors-doctrine.py skips these (skipped_empty), so the gate only warns
# A boolean per file so a client-department file is known where the FAIL/WARN split
# happens. An unreadable naming map leaves __known__ empty: nothing is custom then
# (calling every shipped stub custom would turn every shipped stub into a warning).
_known = _KNOWN_LAYOUT.get("__known__") or set()


def _is_custom_dept(label):
    """True when the top-level department named by ``label`` is the client's own.

    A specialty row ("customer-success/account-management") is judged by its
    container's name, so a new specialty inside a shipped container is not
    called custom on the strength of one word."""
    return bool(_known) and _normalise(label.split("/", 1)[0]) not in _known


def _file_is_custom(p):
    """True when file ``p`` sits in a client's own department (see above)."""
    try:
        top = str(Path(p).relative_to(dd_real)).split("/", 1)[0]
    except ValueError:
        top = ""
    if top:
        return _is_custom_dept(top)
    # A symlink target outside the tree: match the owning department folder.
    for _label, _dept_path, _kids in depts:
        try:
            Path(p).relative_to(_dept_path)
            return _is_custom_dept(_label)
        except ValueError:
            continue
    return False


for label, dept, specialty_kids in depts:
    names = []
    has_side = False   # a department holding roles--from-* containers is not an "empty" one; intake/ and devils-advocate/ alone are (WARN, as on main)
    for r in sorted(dept.iterdir()):
        if r.name in specialty_kids:
            continue   # a specialty inside a container is its own department (examined on its own row)
        if _is_side_dir(r):   # intake/ and devils-advocate/ alone do not stop the empty-department warning
            h = r / "how-to.md"
            if h.is_file():
                files.setdefault(h, bad_reason(h, False))   # present, so it must not be placeholder text
            if r.name.lower() in FLOORED_SIDE:
                n = r.name.lower()
                floor = not _has_live_twin(r, lambda sn: sn.startswith(n + "-") or sn.endswith("--" + n))
                for f in sorted(r.glob("*.md")):
                    if f.is_file() and not f.is_symlink() and f.name not in CORE and f.name != "how-to.md" \
                            and not MERGE_COPY.search(f.name):
                        files.setdefault(f, bad_reason(f, floor))
            continue
        if _is_runtime_media_dir(r):   # not a role (no how-to.md demanded), but a how-to.md that is present must not be placeholder text
            h = r / "how-to.md"
            if h.is_file():
                files.setdefault(h, bad_reason(h, False))
            continue
        if _is_role_dir(r):
            names.append(r.name)
            h = r / "how-to.md"
            files[h] = bad_reason(h, True) if h.is_file() else "missing how-to.md"
    for r in sorted(dept.iterdir()):
        if r.name in specialty_kids or not _is_roles_container(r):
            continue
        has_side = True
        for f in sorted(r.glob("*.md")):
            if not f.is_file() or f.is_symlink() or f.name in CORE:
                continue
            if f.name == "how-to.md":
                # a container's own how-to.md is checked exactly like roles/*.md and the department's
                # own how-to.md: placeholder text fails it, there is no size floor
                files.setdefault(f, bad_reason(f, False))
            else:
                # role documents only (the old department's scaffold files, IDENTITY.md ..., are not
                # roles). Their stems are NOT added to the director check: an old department's
                # director document inside a container must never satisfy THIS department's director.
                files.setdefault(f, bad_reason(f, True))
    roles_sub = dept / "roles"
    if roles_sub.is_dir():
        for f in sorted(roles_sub.glob("*.md")):
            names.append(f.stem)
            files.setdefault(f, bad_reason(f, False))
    top = dept / "how-to.md"
    if top.is_file():
        files.setdefault(top, bad_reason(top, False))
    for f in sorted(dept.glob("*.md")):
        if f.is_file() and not f.is_symlink() and f.name != "how-to.md" and SIG.search(head_text(f)):
            residue.append(f)
    for root, dirs, fs in os.walk(str(dept)):
        dirs[:] = [d for d in dirs if not d.startswith(".") and d.lower() not in ("memory", "r1-carry", "r1-carry-orphan", ".r1-carry", ".r1-carry-orphan")
                   and not (root == str(dept) and d in specialty_kids)]
        if any(part.lower() in SOPDIRS for part in Path(root).relative_to(dept).parts):
            for n in fs:
                p = Path(root) / n
                # inherited core files (USER.md, TOOLS.md ...) are shared copies/links, not SOPs
                if n.endswith(".md") and n not in CORE and p.is_file() and not p.is_symlink():
                    files.setdefault(p, bad_reason(p, False, True))
    if not names and not specialty_kids and not has_side:
        empty_depts.append(label)
    elif not any(DIRECTOR.search(n) for n in names):   # a container still needs its own director
        # F2: a client's own department is judged by the client. Its missing
        # director warns and never fails the gate; a shipped department's
        # missing director still fails.
        (custom_no_director if _is_custom_dept(label) else no_director).append(label)

placeholders = []
stub_warnings = []
custom_thin_warnings = []
for _p, _why in sorted(files.items()):
    if not _why:
        continue
    # Canary round 3 F4 (Trevor decision): ANY placeholder-text stub warns,
    # never fails -- no mark, record or naming-map precondition (C6/R5
    # superseded; R5 still FAILed a client's 11 unmarked stubs, updater rc=2).
    # Thin/empty/missing/unreadable are not placeholder text: still FAIL.
    # F2: a thin (or otherwise short of the floor) file inside a client's OWN
    # department warns instead of failing; a thin copy of one of OUR roles
    # stays a FAIL, and its message names the refresh queue that did not
    # replace it.
    if _why == "placeholder text":
        stub_warnings.append((_p, _why))
    elif _why.startswith("thin") and _file_is_custom(_p):
        custom_thin_warnings.append((_p, _why))
    else:
        placeholders.append((_p, _why))

# ---- 3. broken USER.md links ----
links = broken = 0
broken_list = []
for root, dirs, fs in os.walk(str(dd)):
    dirs[:] = [d for d in dirs if not d.startswith(".") and not BAK.search(d)]
    if "USER.md" in fs:
        p = os.path.join(root, "USER.md")
        if os.path.islink(p):
            links += 1
            if not os.path.exists(p):
                broken += 1
                broken_list.append(p)

# ---- 4. revenue goal (warning only) ----
cands = []
if args.company_config:
    cands.append(Path(args.company_config))
else:
    if os.environ.get("OPENCLAW_COMPANY_CONFIG"):
        cands.append(Path(os.environ["OPENCLAW_COMPANY_CONFIG"]))
    if isinstance(company_root, str) and os.path.isabs(company_root):
        cands.append(Path(company_root) / "company-config.json")
    masters = [Path("/data/openclaw-master-files")] if oc.is_dir() else [Path.home() / "Downloads" / "openclaw-master-files"]
    masters.append(Path.home() / ".openclaw" / "openclaw-master-files")
    found = [p for m in masters for p in (m / "zero-human-company").glob("*/company-config.json")]
    cands += sorted(found, key=lambda p: p.stat().st_mtime, reverse=True)   # several companies: newest wins
cfg = next((c for c in cands if c.is_file()), None)
goal_msg = None
if cfg is None:
    goal_msg = "no company-config.json found"
else:
    try:
        v = json.loads(cfg.read_text(encoding="utf-8")).get("yearlyRevenueGoal")
        # ponytail: any positive number or non-empty text counts as "answered"; no currency parsing
        ok = (isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0) or \
             (isinstance(v, str) and v.strip().lower() not in ("", "null", "none", "n/a", "unknown", "tbd"))
        if not ok:
            goal_msg = "yearlyRevenueGoal is not set in %s" % cfg
    except (OSError, ValueError, AttributeError):
        goal_msg = "cannot read %s" % cfg


# ---- 5. general-task department (hard item: a missing check script FAILS, never WARNs) ----
# general-task-check.sh exits 0 pass / 1 fail / 2 usage / 5 cannot tell. Only 0 passes.
gt_check = os.environ["GT_CHECK"]
gt_verdict, gt_msg, gt_out = "FAIL", "", ""
if not os.path.isfile(gt_check):
    gt_msg = "check script not found: %s (the general-task department cannot be verified)" % gt_check
else:
    try:
        r = subprocess.run(["bash", gt_check, "--departments-dir", str(dd), "--workspace", str(ws)],
                           stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           timeout=120)
        gt_out = r.stdout.decode("utf-8", "ignore").strip()
        if r.returncode == 0:
            gt_verdict, gt_msg = "PASS", "general-task department is present with a real playbook"
        elif r.returncode == 1:
            gt_msg = "general-task department is missing or has no real playbook"
        else:
            gt_verdict = "UNDETERMINED"
            gt_msg = "general-task check exited %d (cannot tell -- never a pass)" % r.returncode
    except (OSError, subprocess.SubprocessError) as e:
        gt_verdict, gt_msg = "UNDETERMINED", "general-task check could not run: %s" % type(e).__name__


def show(items, fmt):
    for it in items[:SHOW]:
        print("    - " + fmt(it))
    if len(items) > SHOW:
        print("    ... and %d more" % (len(items) - SHOW))


def line(item, verdict, msg):
    print("[library-gate-check] %s: %s - %s" % (item, verdict, msg))


def show_custom(items):
    items = list(items)
    for it in items[:CUSTOM_WARN_SHOW]:
        print("    - " + str(it))
    if len(items) > CUSTOM_WARN_SHOW:
        print("    ... and %d more" % (len(items) - CUSTOM_WARN_SHOW))


print("[library-gate-check] departments tree: %s (%d departments)" % (dd, len(depts)))
failed = 0
warned = 0
if placeholders:
    failed += 1
    line("placeholder-files", "FAIL", "%d of %d role playbooks / SOP files are empty, thin or missing (placeholder stubs warn below; thin copies of OUR roles stay a FAIL -- the refresh queue did not replace them)" % (len(placeholders), len(files)))
    show(placeholders, lambda x: "%s (%s)" % (rel(x[0]), x[1]))
elif stub_warnings or custom_thin_warnings:
    line("placeholder-files", "PASS", "0 non-stub role playbooks / SOP files fail (%d placeholder stub(s) reported below)" % (len(stub_warnings) + len(custom_thin_warnings)))
else:
    line("placeholder-files", "PASS", "0 of %d role playbooks / SOP files are placeholders" % len(files))
# Any placeholder stub: named WARNING, never a failure (round 3 F4).
if stub_warnings:
    warned += 1
    line("placeholder-files-custom", "WARN",
         "%d placeholder stub(s) (warning only, update passes)" % len(stub_warnings))
    for _p, _why in stub_warnings[:CUSTOM_WARN_SHOW]:
        print("    - %s (%s)" % (rel(_p), _why))
    if len(stub_warnings) > CUSTOM_WARN_SHOW:
        print("    ... and %d more" % (len(stub_warnings) - CUSTOM_WARN_SHOW))
# F2: a client's own department is warned about by name, never failed. Its
# missing director and its thin files are warnings; the placeholder-files
# and directors verdicts above stay PASS/WARN and "failed" never moves.
if custom_thin_warnings:
    warned += 1
    line("custom-departments", "WARN",
         "%d file(s) in a client's own department are short of the library floor (warning only, update passes)" % len(custom_thin_warnings))
    show_custom("%s (%s)" % (rel(p), w) for p, w in custom_thin_warnings)
if custom_no_director:
    warned += 1
    line("custom-departments-director", "WARN",
         "%d of %d client's own department(s) have no director-named folder (warning only, update passes)" % (len(custom_no_director), len(depts)))
    show_custom(custom_no_director)
if no_director:
    failed += 1
    line("directors", "FAIL", "%d of %d departments have no director" % (len(no_director), len(depts)))
    show(no_director, str)
else:
    line("directors", "PASS", "all %d departments have a director" % (len(depts) - len(empty_depts) - len(custom_no_director)))
if broken:
    failed += 1
    line("user-md-links", "FAIL", "%d of %d USER.md links are broken" % (broken, links))
    show(broken_list, lambda p: os.path.relpath(p, str(dd)))
else:
    line("user-md-links", "PASS", "0 of %d USER.md links are broken" % links)
undetermined = 0
if gt_verdict == "PASS":
    line("general-task", "PASS", gt_msg)
else:
    if gt_verdict == "FAIL":
        failed += 1
    else:
        undetermined += 1
    line("general-task", gt_verdict, gt_msg)
    show([l for l in gt_out.splitlines() if l.strip()], str)
if goal_msg:
    warned += 1
    line("revenue-goal", "WARN", goal_msg + " (warning only; the box's own agent asks its owner)")
else:
    line("revenue-goal", "PASS", "yearlyRevenueGoal is set")
if empty_depts:
    warned += 1
    line("empty-departments", "WARN", "%d departments have no role folders yet, so no director is expected (warning only)" % len(empty_depts))
    show(empty_depts, str)
if residue:
    warned += 1
    line("placeholder-residue", "WARN", "%d other department files still carry placeholder text (warning only)" % len(residue))
    show(residue, rel)
if failed:
    print("[library-gate-check] RESULT: FAIL (%d item%s failed, %d warning%s)" % (failed, "" if failed == 1 else "s", warned, "" if warned == 1 else "s"))
    sys.exit(1)
if undetermined:
    print("[library-gate-check] RESULT: UNDETERMINED (general-task check gave no verdict, %d warning%s) -- exit 5" % (warned, "" if warned == 1 else "s"))
    sys.exit(5)
print("[library-gate-check] RESULT: PASS (%d warning%s)" % (warned, "" if warned == 1 else "s"))
PYEOF
