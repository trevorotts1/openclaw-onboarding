#!/usr/bin/env bash
# library-gate-check.sh -- does THIS box meet the library standard? Read-only.
#
# A box passes only when ALL of these hold (each prints its own verdict line):
#   placeholder-files  0 role playbooks / SOP files that are empty, thin or still
#                      installer placeholder text
#   placeholder-files-custom  a placeholder FILE that the repair step already
#                      left for a human -- in a CUSTOM department: a ROUTED
#                      hand-off notice on the file or an open SOP-NEEDED.json
#                      record for the file/department (C6); in a SHIPPED
#                      department: a frontdoor gaps-left-for-human mark naming
#                      the file, or an open record naming the file itself
#                      (exact path or stash-copy tail) (R5: the actual Monique
#                      layout has shipped-name departments
#                      content/finance/operations-delivery holding stubs the
#                      repair left byte-identical as REVIEW, with no ROUTED
#                      notice and no record naming the live file -- the C6
#                      custom-only rule never saw them) -- is a named WARNING
#                      (every file listed), never a failure. A ROUTED notice
#                      alone in a shipped department still FAILS standalone
#                      (test_onb_stubclean contract); it warns only via the
#                      gaps mark the front door wires from this run's repair.
#                      An UNmarked placeholder still FAILS in every
#                      department. The naming map only guards the
#                      ROUTED/record marks: with no readable map nothing is
#                      downgraded on those marks alone; the frontdoor mark
#                      channel needs no map.
#   directors          every department has a director (the AI CEO department's
#                      director is the AI CEO)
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
#                                       authoring record for a marked stub unreadable /
#                                       gaps-left-for-human mark unreadable)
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
NONROLE = {"sops", "_sops", "scripts", "memory", "roles"}        # not role folders ("roles" holds flat role files)
ROLE_PREFIX = re.compile(r"^\d+-")                               # 00-director-of-<department>, 35-infographic-checklist
# devils-advocate/ and intake/ are NOT roles for the installer (create_role_workspaces.py SKIP_NAMES),
# the repair (repair-placeholder-sops.py NOT_ROLES / CONTAINERS) or verify-wiring.sh
# (NON_ROLE_DIR_NAMES), so the gate does not demand a how-to.md in them either. They are still
# checked: any how-to.md they hold must not be placeholder text, and devils-advocate/'s real content
# files (SOP.md and the DMAIC SOP files) get the same placeholder test AND the size floor.
SIDE = {"devils-advocate", "intake"}
FLOORED_SIDE = {"devils-advocate"}   # whose flat content files also get the 3072-byte floor
SOPDIRS = {"sops", "_sops", "sop"}
# An old department merge left folders named roles--from-<old-department>. Like roles/, each is a
# CONTAINER of flat role documents (<role>.md) beside the old department's scaffold files, never one
# role: it has no how-to.md of its own and must not be scored as a role folder. Every role document
# inside is still checked (placeholder text AND the size floor), and its SOP/ subfolder is still walked.
ROLES_FROM = re.compile(r"^roles--from-.+", re.IGNORECASE)
CORE = {"AGENTS.md", "TOOLS.md", "USER.md", "IDENTITY.md", "SOUL.md", "MEMORY.md", "HEARTBEAT.md", "DREAMS.md", "ROSTER.md"}
DIRECTOR = re.compile(r"director|head-of|chief-.+-officer|ai-ceo", re.IGNORECASE)
SHOW = 15
CUSTOM_WARN_SHOW = 50   # marked-stub warnings: name every file (Monique's 6), never truncate quietly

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

# ---- the departments, in EVERY layout (FR5, Monique Tucker roll 2026-12-06) ----
# After the ten-department consolidation a box holds departments/<department>/<specialty>/
# and every old departments/<specialty> is a symbolic link to the new folder (see
# 23-ai-workforce-blueprint/scripts/department_layout.py). Walking the top level naively
# counted every specialty TWICE (once through its link, once inside the container) and
# scored each specialty inside a container as a ROLE of the container ("missing
# how-to.md"). On Monique's box that was 121 of the 245 reported files. Now:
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


def _is_custom_dept(label):
    """True when a department label (e.g. 'finance-legal/billing-finance' or
    'aim-apparel') is a client CUSTOM department: its last segment is in no
    shipped list. department_of() would say 'custom' for it. False when the
    naming map is unreadable (fail closed: a shipped stub must keep failing)."""
    known = _KNOWN_LAYOUT.get("__known__") or set()
    if not known:
        return False
    last = str(label).split("/")[-1]
    return _normalise(last) not in known


def _load_open_sop_records():
    """Open SOP-NEEDED.json records ('gaps-left-for-human' authoring gaps), or None
    when a manifest that must exist cannot be read (fail closed, never a warning).
    Locations mirror repair-placeholder-sops.py / author-missing-sops.py: explicit
    env, <company_root>/SOP-NEEDED.json, <departments_dir>/../SOP-NEEDED.json.
    Absent everywhere = no records ({}), not unreadable."""
    paths = []
    env = os.environ.get("SOP_NEEDED_JSON") or os.environ.get("WORKFORCE_SOP_NEEDED")
    if env:
        paths.append(Path(env))
    if isinstance(company_root, str) and os.path.isabs(company_root):
        paths.append(Path(company_root) / "SOP-NEEDED.json")
    paths.append(dd.parent / "SOP-NEEDED.json")
    seen = set()
    out = {}
    found_any = False
    for p in paths:
        try:
            rp = str(p.resolve())
        except OSError:
            rp = str(p)
        if rp in seen:
            continue
        seen.add(rp)
        if not p.is_file():
            continue
        found_any = True
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        for r in data.get("records") or []:
            if isinstance(r, dict) and r.get("status") != "authored":
                out.setdefault(str(r.get("how_to_path", "")), []).append(r)
                out.setdefault("dept:" + str(r.get("department", "")), []).append(r)
    return out if found_any else {}


_OPEN_RECORDS = _load_open_sop_records()


def _marked_for_human(path, dept_label):
    """True when the repair/authoring step already left this placeholder for a
    human: the file itself is the ROUTED hand-off notice, or an open
    SOP-NEEDED.json record names this file or its department. None = the
    manifest a custom stub relies on could not be read (fail closed)."""
    try:
        if "WORK HANDLED BY GENERAL-TASK" in head_text(path, HEAD):
            return True
    except OSError:
        pass
    if _OPEN_RECORDS is None:
        return None
    if str(path) in _OPEN_RECORDS:
        return True
    try:
        rp = str(path.resolve())
    except OSError:
        rp = str(path)
    if rp in _OPEN_RECORDS:
        return True
    # role stubs recorded by role folder: <dept>/<role>/how-to.md
    parts = Path(path).parts
    if len(parts) >= 2 and parts[-1] == "how-to.md":
        role_dir = str(Path(*parts[:-1]))
        if role_dir in _OPEN_RECORDS:
            return True
    return (("dept:" + str(dept_label).split("/")[-1]) in _OPEN_RECORDS
            or ("dept:" + str(dept_label)) in _OPEN_RECORDS)


def _load_record_tail_keys():
    """{dept-relative tail: record}: open records keyed by the tail of their
    stored how_to_path after its last 'departments' segment. Monique's 49 open
    records name '.sop-files-stash.*/...' copies, not the live files, so the
    gate's exact-path keys never matched -- the tail (e.g.
    'content/01-specialist/how-to.md') is what ties a record to the live file.
    None = a manifest that must exist cannot be read (fail closed)."""
    if _OPEN_RECORDS is None:
        return None
    out = {}
    for recs in _OPEN_RECORDS.values():
        for r in recs:
            for v in (r.get("how_to_path", ""), r.get("role_folder", "")):
                s = str(v or "")
                if "departments" not in Path(s).parts:
                    continue
                tail = s.rsplit("/departments/", 1)[-1].strip("/")
                if tail:
                    out.setdefault(tail, r)
    return out


_RECORD_TAILS = _load_record_tail_keys()


def _load_gaps_marks():
    """Files the repair step reported gaps-left-for-human in THIS run, as this
    run's channel from the front door (oct4_frontdoor.py writes one relative
    path per line to $WORKFORCE_GAPS_FILE). Returns a set of dept-relative
    tails, an empty set when the channel was never wired (standalone gate
    runs stay exactly as C6 left them), or None when the mark file was wired
    but is unreadable (fail closed, never a warning)."""
    mp = os.environ.get("WORKFORCE_GAPS_FILE") or os.environ.get("GAPS_FILE")
    if not mp:
        return set()
    try:
        return {ln.strip().strip("/") for ln in Path(mp).read_text(encoding="utf-8").splitlines() if ln.strip()}
    except (OSError, ValueError):
        return None


_GAPS_MARKS = _load_gaps_marks()


def _marked_any(path, dept_label):
    """True/False/None: was this placeholder left for a human by any mark the
    repair/front-door already produced this run -- the frontdoor
    gaps-left-for-human file mark, the ROUTED notice on the file, an exact or
    tail match on an open SOP-NEEDED record, or a department-level open
    record. None = a wired mark channel could not be read (fail closed).
    OUTSIDE the naming-map guard: callers supplying the frontdoor mark need
    no map. Returns None only when the record/marks channel is unreadable AND
    no positive mark already matched."""
    try:
        rel_tail = str(Path(path).relative_to(dd_real))
    except ValueError:
        rel_tail = str(path)
    if _GAPS_MARKS is None:
        return None
    if rel_tail in _GAPS_MARKS or str(path) in _GAPS_MARKS:
        return True
    try:
        if "WORK HANDLED BY GENERAL-TASK" in head_text(path, HEAD):
            return True
    except OSError:
        pass
    if _OPEN_RECORDS is None:
        return None
    if str(path) in _OPEN_RECORDS:
        return True
    try:
        rp = str(path.resolve())
    except OSError:
        rp = str(path)
    if rp in _OPEN_RECORDS:
        return True
    parts = Path(path).parts
    if len(parts) >= 2 and parts[-1] == "how-to.md":
        role_dir = str(Path(*parts[:-1]))
        if role_dir in _OPEN_RECORDS:
            return True
    last = str(dept_label).split("/")[-1]
    if (("dept:" + last) in _OPEN_RECORDS or ("dept:" + str(dept_label)) in _OPEN_RECORDS):
        return True
    if _RECORD_TAILS is None:
        return None
    if rel_tail in _RECORD_TAILS:
        return True
    # role-folder tail: <dept>/<role>/how-to.md recorded by its folder
    if rel_tail.endswith("/how-to.md") and rel_tail[:-len("/how-to.md")] in _RECORD_TAILS:
        return True
    return False


def _visible(p):
    return not p.name.startswith((".", "_")) and not BAK.search(p.name)


def _is_roles_container(r):
    return r.is_dir() and _visible(r) and bool(ROLES_FROM.match(r.name))


def _is_side_dir(r):
    return r.is_dir() and _visible(r) and r.name.lower() in SIDE


def _is_runtime_media_dir(r):
    """media/ holding an inbound/ folder is the runtime's staging area for received files (Monique
    Tucker's leadership-planning/master-orchestrator/media), not a role. An old installer bug gave it
    a role scaffold; create_role_workspaces.py never augments it now. Same test as
    repair-placeholder-sops.py is_runtime_media_dir."""
    return r.name.lower() == "media" and (r / "inbound").is_dir()


def _is_own_sop_dir(r):
    """A SOP/ folder directly inside a role folder (00-director-of-<department>/SOP) holds that role's own
    procedures; it is never a role of its own. An old installer bug gave such folders a role scaffold
    (IDENTITY.md, how-to.md ...), which made the director look like a container of roles. A SOP/ folder
    anywhere else can be a real role (publishing-studio/SOP is the SOP-Writer) and is still scored as one."""
    return r.name.lower() == "sop" and bool(ROLE_PREFIX.match(r.parent.name))


def _is_role_dir(r):
    return r.is_dir() and _visible(r) and r.name.lower() not in NONROLE and r.name.lower() not in SIDE \
        and not _is_runtime_media_dir(r) and not _is_own_sop_dir(r) \
        and not ROLES_FROM.match(r.name) \
        and ((r / "how-to.md").is_file() or (r / "IDENTITY.md").is_file())


def _real(p):
    try:
        return p.resolve()
    except (OSError, RuntimeError):
        return p


def department_folders(root):
    """[(label, real_path, specialty_child_names)] -- one row per real folder."""
    layout = _load_layout_map()
    top = [e for e in sorted(root.iterdir()) if _visible(e) and e.is_dir()]
    link_targets = {_real(e) for e in top if e.is_symlink()}

    def specialty_child(container, child):
        if layout.get(child.name) == container.name and child.name != container.name:
            return True
        # no naming map: a linked child that holds role folders is a specialty, while a
        # linked role folder (00-director-of-<department>) holds none and stays a role.
        return _real(child) in link_targets and any(_is_role_dir(g) for g in child.iterdir())

    rows, seen, covered = [], set(), set()
    for e in top:
        if e.is_symlink():
            continue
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
        real = _real(e)
        # an alias of a folder already examined (a specialty, or a container's role folder)
        if real in seen or real in covered or not real.is_dir():
            continue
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
empty_depts = []   # no role folders at all: repair-directors-doctrine.py skips these (skipped_empty), so the gate only warns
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
                for f in sorted(r.glob("*.md")):
                    if f.is_file() and not f.is_symlink() and f.name not in CORE and f.name != "how-to.md":
                        files.setdefault(f, bad_reason(f, True))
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
        dirs[:] = [d for d in dirs if not d.startswith(".") and d.lower() != "memory"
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
        no_director.append(label)

# Which department label owns each examined file (last label segment decides
# custom-vs-shipped). The department rows above already resolved the layout;
# this is only an ownership lookup for the files dict.
_file_dept = {}
for _label, _dept, _kids in depts:
    for _p in files:
        try:
            _p.relative_to(_dept)
        except ValueError:
            continue
        _rel = _p.relative_to(_dept)
        if _rel.parts and _rel.parts[0] in _kids:
            continue  # a specialty inside a container is its own department row
        _file_dept[_p] = _label

placeholders = []
custom_warnings = []
marked_warnings = []
custom_unreadable = []
for _p, _why in sorted(files.items()):
    if not _why:
        continue
    _label = _file_dept.get(_p, "")
    # R5: a marked stub warns -- custom departments on any mark (C6), shipped
    # departments only on the gaps mark or a file-specific record (below).
    # The frontdoor gaps-left-for-human mark needs no naming map; the ROUTED /
    # SOP-NEEDED marks keep the C6 map guard, so with no readable map a
    # shipped stub only warns on the frontdoor mark. An unmarked stub fails.
    _m = _marked_any(_p, _label)
    if _m is True:
        try:
            _rel_p = str(Path(_p).relative_to(dd_real))
        except ValueError:
            _rel_p = str(_p)
        _in_gaps = _rel_p in (_GAPS_MARKS or set())
        _is_custom = bool(_label and _is_custom_dept(_label))
        # A file-specific SOP-NEEDED tail match (the stash-copy records) warns
        # in any department: the record names this exact file's tail. A bare
        # ROUTED notice in a shipped department does NOT warn standalone --
        # test_onb_stubclean pins edited ROUTED stubs failing the gate; the
        # Monique media ROUTED stub warns via its gaps mark when the front
        # door wires this run's repair REVIEW lines. A department-level
        # record alone keeps the C6 custom guard.
        _file_rec = _rel_p in (_RECORD_TAILS or {}) or str(_p) in (_OPEN_RECORDS or {})
        if _in_gaps or _is_custom or _file_rec:
            marked_warnings.append((_p, _why))
            continue
    elif _m is None:
        custom_unreadable.append(_p)
        continue
    placeholders.append((_p, _why))  # ponytail: unmarked stubs fail; _file_dept misses (label="") also land here unless _m matched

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


print("[library-gate-check] departments tree: %s (%d departments)" % (dd, len(depts)))
failed = 0
warned = 0
if placeholders:
    failed += 1
    line("placeholder-files", "FAIL", "%d of %d role playbooks / SOP files are empty, thin or placeholder" % (len(placeholders), len(files)))
    show(placeholders, lambda x: "%s (%s)" % (rel(x[0]), x[1]))
elif marked_warnings:
    line("placeholder-files", "PASS", "0 unmarked role playbooks / SOP files are placeholders (%d marked stub(s) left for a human reported below)" % len(marked_warnings))
elif custom_warnings:
    line("placeholder-files", "PASS", "0 shipped role playbooks / SOP files are placeholders (%d custom-department stub(s) reported below)" % len(custom_warnings))
else:
    line("placeholder-files", "PASS", "0 of %d role playbooks / SOP files are placeholders" % len(files))
# Stubs left for a human (CANARY C6 + R5): named WARNING, never a failure --
# in custom departments (C6) and, for frontdoor-marked or record-matched
# stubs, in shipped departments too. An unmarked stub stays a failure above.
if marked_warnings:
    warned += 1
    line("placeholder-files-custom", "WARN",
         "%d placeholder file(s) left for a human (gaps-left-for-human; warning only, update passes)" % len(marked_warnings))
    for _p, _why in marked_warnings[:CUSTOM_WARN_SHOW]:
        print("    - %s (%s)" % (rel(_p), _why))
    if len(marked_warnings) > CUSTOM_WARN_SHOW:
        print("    ... and %d more" % (len(marked_warnings) - CUSTOM_WARN_SHOW))
if custom_warnings:
    warned += 1
    line("placeholder-files-custom", "WARN",
         "%d placeholder file(s) in custom departments left for a human (gaps-left-for-human; warning only, update passes)" % len(custom_warnings))
    for _p, _why in custom_warnings[:CUSTOM_WARN_SHOW]:
        print("    - %s (%s)" % (rel(_p), _why))
    if len(custom_warnings) > CUSTOM_WARN_SHOW:
        print("    ... and %d more" % (len(custom_warnings) - CUSTOM_WARN_SHOW))
if no_director:
    failed += 1
    line("directors", "FAIL", "%d of %d departments have no director" % (len(no_director), len(depts)))
    show(no_director, str)
else:
    line("directors", "PASS", "all %d departments have a director" % (len(depts) - len(empty_depts)))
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
# A marked stub whose authoring record / gaps mark could not be read cannot be
# called "left for a human": never a warning, never a pass. Exit 5 (cannot tell)
# unless a hard failure already decided the run.
if custom_unreadable:
    undetermined += 1
    line("placeholder-files-custom", "UNDETERMINED",
         "%d placeholder file(s) cannot be verified against SOP-NEEDED.json / gaps-left-for-human marks (unreadable -- cannot tell, never a warning)" % len(custom_unreadable))
    show(custom_unreadable, rel)
if failed:
    print("[library-gate-check] RESULT: FAIL (%d item%s failed, %d warning%s)" % (failed, "" if failed == 1 else "s", warned, "" if warned == 1 else "s"))
    sys.exit(1)
if undetermined:
    print("[library-gate-check] RESULT: UNDETERMINED (general-task check gave no verdict, %d warning%s) -- exit 5" % (warned, "" if warned == 1 else "s"))
    sys.exit(5)
print("[library-gate-check] RESULT: PASS (%d warning%s)" % (warned, "" if warned == 1 else "s"))
PYEOF
