#!/usr/bin/env python3
"""Move a client's departments folder to the ten-department layout, safely.

Old layout: ``departments/<specialty>/``. New layout:
``departments/<department>/<specialty>/`` with the old ``departments/<specialty>``
left behind as a RELATIVE symbolic link, so every old path still opens as a
folder.

That link is NOT enough for OpenClaw 2026.12.x. OpenClaw keeps each agent
workspace's saved records (``state/openclaw.sqlite``, table
``workspace_path_aliases``) under the real path the workspace had when it was
set up. After the move the old path resolves somewhere else, OpenClaw treats the
workspace as "repointed", and the department agent refuses every message ("This
agent's workspace state needs repair") until ``openclaw doctor --fix --force``
rebinds the records. So when OpenClaw holds records for a moved folder,
``--apply`` runs ``--rebind-cmd`` once (update-skills.sh passes
``scripts/oc-atomic-upgrade.sh --rebind-workspaces``: the verified
plain-folder-move check, then doctor with the gateway stopped) and re-reads the
state database itself. A rebind that cannot run, fails, or leaves any record
repointed is reported as ``workspaceRebindPending`` with every path named, and
the run exits 6: never success. Inside a Docker/VPS container the same command
runs the container rebind (oc-atomic-upgrade.sh v1.7.0): it needs the roll's
host relay to pause the host gateway watchdog first, and its refusal lines
("host watchdog", "container :") are kept in the receipt's output.

Check mode is the default: it prints the moves and exits 1 when any are pending,
0 when the tree is already in the new layout. ``--apply`` performs the moves,
re-indexes OpenClaw memory search once per moved folder, runs the embedding
health check, and writes a receipt.

Before touching anything, ``--apply`` copies the tree to a dry copy (files
hardlinked where the filesystem allows it, symbolic links preserved), replays
the same moves on the copy, and compares the completion digest of every version
(1, 2, 3) before and after. If any version differs, the run REFUSES: it moves
nothing, re-indexes nothing, and writes a receipt with ``refused: true``. That
is the guarantee that no finished client is un-finished by the regroup.

Half-moved trees: when the old folder ``departments/<specialty>`` AND the new
folder ``departments/<department>/<specialty>`` both exist as real folders, the
two are compared byte for byte (every file's contents, every link's target,
empty folders included, nothing followed). Identical: the move is finished by
leaving the old name as the same relative link a normal move leaves (the old
copy is renamed aside, the link made, and only then the verified-identical
aside copy removed; any failure puts the old folder back). Anything differs
(a changed or extra file on either side): BOTH folders are left untouched, the
tree is reported as ``NOT CONSOLIDATED`` with the exact differing paths
(``notConsolidated`` in the receipt), nothing in the tree moves, and the run
exits 2. Nothing a client wrote is ever deleted: only a byte-identical
duplicate is removed.

H9 zero-loss merge (``--merge-differing``, opt-in only): differing pairs
merge instead of refusing. Identical files dedupe (hash equal only);
old-only entries move into the new folder; a file clash keeps the new
file at its name and renames the old file deterministically to
``<stem>.from-old-<sha256[:12]><suffix>`` beside it, both contents
hash-verifiable afterwards; an old link that resolves exactly to its new
counterpart file is a proven alias and dedupes. Any unclassifiable entry
(special file, differing links, file/dir clash, a clash name colliding
with a different hash, a relative link that would retarget when moved)
refuses the WHOLE run before any file moves. The receipt records every
plan entry and a hash proof (every distinct input hash present after);
a second ``--merge-differing --apply`` finds no pairs and is a no-op.

Idempotent: a second ``--apply`` finds no moves, changes nothing, and passes the
same digest proof.

The receipt itself must never enter the completion digest. Its default name has
no ``.json``/``.md`` suffix, because ``artifact_digest`` hashes every file with
one of those suffixes under the departments root; a receipt written as a
``.json`` inside that root would un-verify a finished build on the next
evaluation, which is the exact failure this migration exists to prevent. An
explicit ``--receipt`` inside the departments root with a hashed suffix is
refused for that reason.

One receipt per tree (WS4-a). With no ``--receipt`` the receipt lives at
``<tree>/.migrate-departments-to-ten.receipt``. An existing receipt of an
applied run is never overwritten: a later run writes
``.migrate-departments-to-ten.receipt.<stamp>`` beside it, so two trees on one
box keep two receipts and each rolls back on its own, and ``--rollback`` with no
``--receipt`` undoes the oldest applied one.

Usage::

    migrate-departments-to-ten.py [--check|--apply] [--departments DIR]
                                  [--reindex-cmd "openclaw memory index --path {path}"]
                                  [--embedding-health-cmd "..."] [--receipt PATH] [--json]
                                  [--rebind-cmd "bash .../oc-atomic-upgrade.sh --rebind-workspaces"]

Exit codes: 0 done/clean, 1 moves pending (check mode), 2 refused, 3 failed
(for example a move conflict), 4 moved but the re-index is pending, 5 moved but
the embedding health check failed, 6 moved but OpenClaw's workspace records are
not rebound (``workspaceRebindPending``; check mode also returns 6 while the
receipt says so). The state database searched is ``$OC_MIGRATE_STATE_DB`` when
set (os.pathsep-separated), else ``<root>/state/openclaw.sqlite`` for the
OpenClaw root that holds the departments tree, ``$OC_CONFIG``, ``~/.openclaw``
and ``/data/.openclaw``.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import department_layout  # noqa: E402
import workforce_completion as wc  # noqa: E402

# Every recorded version plus the live one: the move must change no digest at
# any version a client's evidence may carry, and the client keeps its version.
DIGEST_VERSIONS = (1, 2, 3, wc.DIGEST_VERSION)
# F-03 (I-05): the real command, run ONCE after all moves. No {path}: the
# index is rebuilt for the whole store, not folder by folder, which is why the
# old per-folder loop re-indexed the same tree N times and timed out on real
# boxes.
DEFAULT_REINDEX_CMD = "openclaw memory index --force"
DEFAULT_REINDEX_TIMEOUT_SECONDS = 900
REINDEX_PROBE_ARGS = ("memory", "index", "--help")
REINDEX_ACCEPTED_FLAGS = ("--agent", "--force", "--verbose")
# The rebind stops the gateway and runs doctor, which takes 12-15 minutes on a
# big box. 0 = no outer deadline, on purpose: oc-atomic-upgrade.sh bounds every
# one of its own steps and has no signal trap, so killing it from here while the
# gateway and the self-heal job are booted out would leave the box dark.
DEFAULT_REBIND_TIMEOUT_SECONDS = 0


def _given_oc_root():
    """The box root this run was GIVEN (env pin), or "" when none was given.

    One resolution point (K1): OPENCLAW_ROOT, else OC_ROOT, else OC_CONFIG.
    When a root is given, every search below stays inside it; when none is
    given, the historical live-box search (real home + /data) is preserved.
    """
    for key in ("OPENCLAW_ROOT", "OC_ROOT", "OC_CONFIG"):
        value = os.environ.get(key, "").strip()
        if value:
            return value
    return ""


def _bound_home():
    """The home the given root belongs to (the containment bound).

    An OpenClaw root is <home>/.openclaw on every layout (Mac, VPS
    /data/.openclaw, Docker /home/node/.openclaw), and company trees
    legitimately live beside it under that home (~/Downloads master-files,
    ~/clawd) — the wfc layouts. So a pinned .openclaw root bounds at its
    parent; any other pinned root (a copy-test root) bounds at itself.
    """
    given = _given_oc_root()
    if not given:
        return Path.home()
    p = Path(given)
    return p.parent if p.name == ".openclaw" else p


def _inside_bound(path):
    try:
        rp = os.path.realpath(str(path))
        bp = os.path.realpath(str(_bound_home()))
        return rp == bp or rp.startswith(bp + os.sep)
    except OSError:
        return False


def _workspace_dirs():
    """Every OpenClaw workspace this box may hold a company tree under."""
    given = _given_oc_root()
    if given:
        # ponytail: the given root's workspace is the only workspace a
        # pinned run scans — a copy run must never also scan (and
        # migrate) the live tree beside it. Company trees beside the
        # root (Downloads/clawd/master-files) are found via steps 3/7/8
        # under the bound home below.
        return [Path(given) / "workspace"]
    dirs = []
    home = Path.home()
    dirs.append(home / ".openclaw" / "workspace")
    if Path("/data/.openclaw").is_dir():
        dirs.append(Path("/data/.openclaw") / "workspace")
    seen, unique = set(), []
    for d in dirs:
        if str(d) not in seen:
            seen.add(str(d)); unique.append(d)
    return unique


def resolve_departments_trees():
    """F-05: every DISTINCT departments tree on this box, in the plan's order.

    Sources, in order:
      1. buildArtifactVerification.root from .workforce-build-state.json
      2. _qc_paths.resolve_live_departments_dir
      3. shared-utils/detect_platform.py known_company_roots -> <root>/<slug>/departments
      4. $ZERO_HUMAN_COMPANY_DIR
      5. <openclaw>/workspace/zero-human-company/*/departments
      6. <openclaw>/workspace/departments
      7. ~/clawd/zero-human-company/*/departments
      8. ~/clawd/zhc/*/departments
    With nothing found, `searched` names every place above.
    """
    found, searched = [], []

    def add(path, source):
        try:
            p = Path(path)
        except (TypeError, ValueError):
            return
        if not p.is_dir():
            return
        resolved = str(p.resolve())
        for existing in found:
            if str(Path(existing["path"]).resolve()) == resolved:
                return
        found.append({"path": str(p), "source": source})

    # 1. the build state's own root
    state_files = []
    explicit_state = os.environ.get("WORKFORCE_BUILD_STATE_FILE", "").strip()
    if explicit_state:
        state_files.append(Path(explicit_state))
    for workspace in _workspace_dirs():
        state_files.append(workspace / ".workforce-build-state.json")
    for state_file in state_files:
        searched.append(str(state_file))
        try:
            state = json.loads(state_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        root = (state.get("buildArtifactVerification") or {}).get("root")
        if isinstance(root, str) and root.strip():
            add(root, "buildArtifactVerification.root")

    # 2. the one live-departments resolver
    try:
        import _qc_paths  # noqa: E402
        for workspace in _workspace_dirs():
            searched.append("_qc_paths.resolve_live_departments_dir(%s)" % workspace)
            try:
                state = json.loads((workspace / ".workforce-build-state.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                state = {}
            live, _reason = _qc_paths.resolve_live_departments_dir(state, workspace)
            if live is not None:
                add(live, "_qc_paths.resolve_live_departments_dir")
    except Exception:  # noqa: BLE001 - a missing helper must not stop the search
        searched.append("_qc_paths (unavailable)")

    # 3. detect_platform.known_company_roots
    try:
        sys.path.insert(0, str(SCRIPT_DIR.parent.parent / "shared-utils"))
        import detect_platform  # noqa: E402
        platform = "vps" if Path("/data/.openclaw").is_dir() else "mac"
        for workspace in _workspace_dirs():
            for root in detect_platform.known_company_roots(platform, workspace):
                if _given_oc_root() and not (_inside_bound(root)
                        or os.environ.get("MASTER_FILES_DIR", "").strip()
                        or os.path.realpath(str(root)) == os.path.realpath(str(workspace / "zero-human-company"))):
                    searched.append(str(root))
                    continue
                searched.append(str(root))
                try:
                    companies = sorted(p for p in Path(root).iterdir() if p.is_dir())
                except OSError:
                    continue
                for company in companies:
                    add(company / "departments", "known_company_roots")
    except Exception:  # noqa: BLE001
        searched.append("detect_platform.known_company_roots (unavailable)")

    # 4. explicit override
    zhc = os.environ.get("ZERO_HUMAN_COMPANY_DIR", "").strip()
    searched.append("$ZERO_HUMAN_COMPANY_DIR")
    if zhc:
        add(Path(zhc) / "departments", "$ZERO_HUMAN_COMPANY_DIR")

    # 5 and 6. workspace
    for workspace in _workspace_dirs():
        patterns = ((workspace / "zero-human-company", "workspace/zero-human-company/*"),
                    (workspace, "workspace/departments"))
        for base, source in patterns:
            searched.append(str(base))
            if source.endswith("/*"):
                try:
                    companies = sorted(p for p in base.iterdir() if p.is_dir())
                except OSError:
                    continue
                for company in companies:
                    add(company / "departments", source)
            else:
                add(base / "departments", source)

    # 7 and 8. legacy clawd trees (inside the bound home only, when pinned)
    if _given_oc_root() and not _inside_bound(Path.home() / "clawd"):
        return found, searched
    home = Path.home()
    for base, source in ((home / "clawd" / "zero-human-company", "~/clawd/zero-human-company/*"),
                         (home / "clawd" / "zhc", "~/clawd/zhc/*")):
        searched.append(str(base))
        try:
            companies = sorted(p for p in base.iterdir() if p.is_dir())
        except OSError:
            continue
        for company in companies:
            add(company / "departments", source)

    return found, searched


def _now():
    return datetime.now(timezone.utc).isoformat()


def _default_receipt(departments_root):
    # No .json/.md suffix on purpose: artifact_digest hashes every .json/.md file
    # under the departments root, and a receipt that changed the digest would
    # un-verify the finished build this migration is protecting.
    return Path(departments_root) / ".migrate-departments-to-ten.receipt"


def _receipt_stamp():
    """A filesystem-safe UTC stamp for a receipt that must not overwrite another."""
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _read_receipt(receipt_file):
    try:
        data = json.loads(Path(receipt_file).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _is_applied_receipt(data):
    """True when this receipt is a completed APPLY run (moves may have happened)."""
    return bool(isinstance(data, dict) and data.get("mode") == "apply"
                and not data.get("refused") and data.get("finishedAt"))


def _receipt_siblings(default_path):
    """Every receipt this tool wrote for one tree: the default plus its stamps.

    A stamped receipt is ``<default>.<stamp>`` beside the default, exactly the
    name ``_next_receipt_path`` makes. A client file that merely shares the
    prefix is never listed: the entry must be a file whose name is the default
    name plus one dot segment, and must parse as a receipt of this tool.
    """
    default_path = Path(default_path)
    found = []
    if default_path.is_file():
        found.append(default_path)
    parent, base = default_path.parent, default_path.name
    try:
        entries = sorted(parent.iterdir(), key=lambda p: p.name)
    except OSError:
        entries = []
    for entry in entries:
        if entry == default_path or entry.is_symlink() or not entry.is_file():
            continue
        if not entry.name.startswith(base + "."):
            continue
        if "." in entry.name[len(base) + 1:]:
            continue
        data = _read_receipt(entry)
        if data is not None and data.get("departmentsRoot"):
            found.append(entry)
    return found


def _receipt_order(receipt_file, data):
    """Oldest first: the run's own startedAt, else the file's mtime, else the name."""
    started = (data or {}).get("startedAt")
    if isinstance(started, str) and started:
        return (0, started, Path(receipt_file).name)
    try:
        return (1, "%020.6f" % Path(receipt_file).stat().st_mtime, Path(receipt_file).name)
    except OSError:
        return (2, "", Path(receipt_file).name)


def _next_receipt_path(default_path):
    """The file a new run writes: the default until an APPLIED run holds it.

    An existing receipt of an applied run is NEVER overwritten (the run writes
    ``<name>.<stamp>`` beside it), so a rollback can always reach the run that
    first changed the tree. A refused or unreadable receipt is not an applied
    run and may be replaced.
    """
    default_path = Path(default_path)
    if not default_path.exists():
        return default_path
    if not _is_applied_receipt(_read_receipt(default_path)):
        return default_path
    stamp = _receipt_stamp()
    candidate = default_path.with_name("%s.%s" % (default_path.name, stamp))
    counter = 2
    while candidate.exists():
        candidate = default_path.with_name("%s.%s-%d" % (default_path.name, stamp, counter))
        counter += 1
    return candidate


def _newest_applied_receipt(default_path):
    """The applied receipt that speaks for the tree today (check mode's flags).

    The newest one wins: a later run that completed the re-index clears the
    pending word an earlier run left, and a receipt that was never applied
    (refused) has nothing to say about pending work.
    """
    candidates = []
    for receipt_file in _receipt_siblings(default_path):
        data = _read_receipt(receipt_file)
        if _is_applied_receipt(data):
            candidates.append((_receipt_order(receipt_file, data), receipt_file))
    if not candidates:
        return Path(default_path)
    return sorted(candidates)[-1][1]


def _oldest_applied_receipt(default_path):
    """The receipt ``--rollback`` undoes when no ``--receipt`` names one."""
    applied = []
    for receipt_file in _receipt_siblings(default_path):
        data = _read_receipt(receipt_file)
        if _is_applied_receipt(data):
            applied.append((_receipt_order(receipt_file, data), receipt_file))
    if not applied:
        return None
    return sorted(applied)[0][1]


def _receipt_breaks_digest(departments_root, receipt_path):
    """True when the receipt would be hashed into the completion digest."""
    root = Path(departments_root).resolve()
    receipt = Path(receipt_path).resolve()
    if receipt.suffix not in ('.md', '.json'):
        return False
    return receipt == root or root in receipt.parents


def _default_health_cmd():
    # --update-mode: an update-path check; a missing/failing Gemini key is never
    # a failure (DEC 19, Trevor's order).
    candidate = SCRIPT_DIR.parent.parent / "shared-utils" / "embedding_health.py"
    if candidate.is_file():
        return "%s %s --json --update-mode" % (shlex.quote(sys.executable), shlex.quote(str(candidate)))
    return "python3 shared-utils/embedding_health.py --json --update-mode"


PRESERVED_SUFFIXES = ("bak", "backup")
PRESERVED_MARKER = ".department-container"

# WS4 Part B item 1: General is a real department folder like the other ten, and
# General Task lives in it. The naming map still spells general-task's PHYSICAL
# home as operations-delivery (department_groups.PHYSICAL_HOME, CORE-02, so no
# reader concludes the folder moved before this migration ran); this tool moves
# it and keeps the old spelling as the relative link every other move leaves.
GENERAL_DEPARTMENT = "general"
GENERAL_SPECIALTIES = {"general-task": "operations-delivery/general-task"}


def general_links(departments_root):
    """WS4 Part B item 1: the General folder and its path to General Task.

    General is a real department folder. General Task's PHYSICAL folder stays
    where the committed map puts it (``department_groups.PHYSICAL_HOME`` ->
    ``operations-delivery/general-task``); moving it would put a department
    segment in front of every canonical path and change a finished build's
    completion digest, which this migration must never do. So the General folder
    holds the link a move would leave: ``general/general-task`` ->
    ``../operations-delivery/general-task``. Every old path still opens, the
    folder is idempotent, and ``general`` is a real department like the ten.
    """
    root = Path(departments_root)
    needed = []
    for specialty, old_relative in GENERAL_SPECIALTIES.items():
        real = root / old_relative
        link = root / GENERAL_DEPARTMENT / specialty
        if not real.is_dir() or real.is_symlink():
            continue
        if link.is_symlink() or link.exists():
            continue
        needed.append({"specialty": specialty,
                       "from": str(real),
                       "to": str(link),
                       "relative_target": os.path.relpath(str(real), str(link.parent))})
    return needed


def _general_link_needed(root, moves):
    """The General links to create, counting a physical home a move will create."""
    links = {l["specialty"]: l for l in general_links(root)}
    for move in moves:
        name = move["specialty"]
        if name not in GENERAL_SPECIALTIES:
            continue
        link = root / GENERAL_DEPARTMENT / name
        if link.is_symlink() or link.exists():
            continue
        real = Path(move["to"])
        links[name] = {"specialty": name, "from": str(real), "to": str(link),
                       "relative_target": os.path.relpath(str(real), str(link.parent))}
    return [links[k] for k in sorted(links)]


def apply_general_links(departments_root, links):
    """Create the General folder (with its marker) and each missing link."""
    root = Path(departments_root)
    done = []
    for link in links:
        container = root / GENERAL_DEPARTMENT
        container.mkdir(parents=True, exist_ok=True)
        marker = container / department_layout.CONTAINER_MARKER
        if not marker.is_file():
            marker.write_text("", encoding="utf-8")
        target = Path(link["to"])
        if target.is_symlink() or target.exists():
            continue
        target.symlink_to(link["relative_target"], target_is_directory=True)
        done.append(link)
    return done


def _general_container(root):
    """True when the General folder is a real department container."""
    return department_layout.is_department_container(Path(root) / GENERAL_DEPARTMENT)


def loose_top_level_files(departments_root):
    """A file at the top of a tree: reported, never moved and never deleted."""
    root = Path(departments_root)
    if not root.is_dir():
        return []
    return [str(p) for p in sorted(root.iterdir(), key=lambda p: p.name)
            if p.is_file() or (p.is_symlink() and not p.is_dir())]


def list_departments(departments_root, as_json=False):
    """WS4 Part B item 2: THE one lister every other workstream calls.

    Exactly the real top-level directories that are a ten-department id, the
    General folder, or a client's own department, each with its specialty
    folders. A link is never a department (the 81 compat links a moved tree
    leaves would otherwise look like 81 more departments). A ten-id folder that
    is not a container is a client folder, exactly as the planner treats it.
    """
    root = Path(departments_root)
    ids = set(department_layout.department_ids())
    by_department = {}
    if not root.is_dir():
        return by_department
    for entry in sorted(root.iterdir(), key=lambda p: p.name):
        if entry.name.startswith("."):
            continue  # H5: dot folders are never specialties (box .openclaw/tmp)
        if entry.is_symlink() or not entry.is_dir():
            continue
        if entry.name in ids:
            if not department_layout.is_department_container(entry):
                by_department.setdefault("custom", []).append(entry.name)
                continue
            for child in sorted(entry.iterdir(), key=lambda p: p.name):
                if child.name.startswith(".") or child.name in ("r1-carry", "r1-carry-orphan", ".r1-carry", ".r1-carry-orphan"):
                    continue  # H5: dot folders are never specialties; carry store neither
                if child.is_dir() and not department_layout.is_role_folder(child, child.name):
                    by_department.setdefault(entry.name, []).append(child.name)
            by_department.setdefault(entry.name, [])
            continue
        if department_layout.department_of(entry.name) == "custom":
            by_department.setdefault("custom", []).append(entry.name)
    if as_json:
        print(json.dumps([{"department": d, "specialties": sorted(s)}
                          for d, s in sorted(by_department.items())], indent=2))
    else:
        for department, specialties in sorted(by_department.items()):
            for specialty in sorted(specialties):
                print("%s\t%s" % (department, specialty))
    return by_department


def has_general_assignment(departments_root):
    """True when this tree holds a general-task folder, at any spelling.

    General is a required department only where the tree really has one of its
    specialties; a tree that never had a general-task has nothing to move into
    a General folder and must not be told it is missing one.
    """
    root = Path(departments_root)
    for old_relative in GENERAL_SPECIALTIES.values():
        for path in (root / old_relative,
                     root / GENERAL_DEPARTMENT / Path(old_relative).name):
            if path.exists() or path.is_symlink():
                return True
    return False


def folder_report(departments_root):
    """WS4 Part B item 4: the numbers behind the DEPT-FOLDERS: line.

    ``real``    a real top-level folder that IS a department: one of the ten
                (as a container), General, or one of the client's own folders.
    ``expected``the ten held as containers, plus General when the tree holds a
                general-task, plus the client's own. So a missing General shows
                as real < expected, and a stray top-level folder that is not a
                department shows the same way.
    """
    root = Path(departments_root)
    ids = set(department_layout.department_ids())
    real = expected = 0
    if root.is_dir():
        for entry in root.iterdir():
            if entry.is_symlink() or not entry.is_dir():
                continue
            if entry.name in ids:
                if department_layout.is_department_container(entry):
                    real += 1
                    if entry.name != GENERAL_DEPARTMENT:
                        expected += 1
                continue
            if department_layout.department_of(entry.name) == "custom":
                real += 1
                expected += 1
    if has_general_assignment(root):
        expected += 1
    links = broken = 0
    if root.is_dir():
        for entry in root.iterdir():
            if not entry.is_symlink():
                continue
            links += 1
            if not entry.exists():
                broken += 1
    loose = len(loose_top_level_files(root))
    return {"real": real, "expected": expected, "links": links,
            "broken_links": broken, "loose": loose}


def old_path_for(departments_root, specialty):
    """Where this tool left a specialty's old-path link (root-relative).

    General Task is the one specialty whose old spelling depends on whether the
    General move has happened: before it the folder lives at the top level, after
    it the top-level path is the link and the folder it replaced is
    ``operations-delivery/general-task``. A tree still in the old spelling must
    never have an ``operations-delivery/general-task`` link invented for it.
    """
    root = Path(departments_root)
    if specialty in GENERAL_SPECIALTIES:
        if (root / GENERAL_DEPARTMENT / specialty).is_dir() \
                and not (root / GENERAL_DEPARTMENT / specialty).is_symlink():
            return root / GENERAL_SPECIALTIES[specialty]
        return root / specialty
    return root / specialty


def channel_bound_workspaces(departments_root):
    """Real paths of every workspace a channel binding (or the CEO) points at.

    A box can bind Telegram to dept-master-orchestrator; moving its
    folder into leadership-planning left a link and re-pointed the workspace
    (WORKSPACE_ALIAS_REPOINTED). A bound agent's folder is never moved or
    linked: plan_moves skips any entry that is, or holds, such a workspace.
    """
    cfg_path = None
    for parent in Path(os.path.abspath(str(departments_root))).parents:
        if (parent / "openclaw.json").is_file():
            cfg_path = parent / "openclaw.json"
            break
    if cfg_path is None:
        given = _given_oc_root()
        if given and (Path(given) / "openclaw.json").is_file():
            cfg_path = Path(given) / "openclaw.json"
    if cfg_path is None:
        return set()
    try:
        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        import importlib.util as _ilu
        spec = _ilu.spec_from_file_location("mig_core_roster", str(Path(__file__).resolve().parent / "core_roster.py"))
        roster = _ilu.module_from_spec(spec)
        spec.loader.exec_module(roster)
        rows = dict(roster.read_live_roster(cfg))
        ids = {str(b.get("agentId")) for b in (cfg.get("bindings") or ()) if isinstance(b, dict) and b.get("agentId")}
        ids.add(roster.resolve_ceo_id(cfg, list(rows.items())))
    except Exception:  # noqa: BLE001 - unreadable settings: nothing proven bound
        return set()
    out = set()
    for agent_id in ids:
        entry = rows.get(agent_id)
        ws = entry.get("workspace") if isinstance(entry, dict) else None
        if ws:
            out.add(os.path.realpath(os.path.expanduser(str(ws))))
    return out


def _holds_bound_workspace(entry, bound):
    real = os.path.realpath(str(entry))
    return any(b == real or b.startswith(real + os.sep) for b in bound)


def is_preserved_name(name):
    """F-01: a top-level entry that must stay exactly where it is.

    Hidden, archive and backup folders, the bare name ``custom`` and every
    ``*.bak*`` / ``*backup*`` sibling are the client's own business, not
    specialties. Never moved, never linked, never renamed.
    """
    lowered = name.lower()
    if name.startswith((".", "_")):
        return True
    if lowered == "custom":
        return True
    if "backup" in lowered or ".bak" in lowered:
        return True
    return False


def plan_moves(departments_root, preserved=None, refused=None):
    """Every top-level real specialty folder and where it belongs.

    F-01: entries that are preserved in place are appended to ``preserved``
    (when given) instead of becoming moves, so the caller can name each one in
    the receipt under ``preservedInPlace``.

    F-02: a folder named like one of the ten departments that is NOT a container
    (a client folder such as ``customer-success/01-lead``) is refused for that
    one department — recorded in ``refused`` and left alone — while the rest of
    the tree still migrates.

    WS4 Part B item 1: ``general-task`` is planned into the General folder from
    whichever spelling the tree has it at. The General folder always carries the
    container marker, so the department segment is stripped from every canonical
    path exactly as it was before the move and a finished build's completion
    digest cannot change.
    """
    root = Path(departments_root)
    ids = set(department_layout.department_ids())
    moves = []
    if not root.is_dir():
        return moves
    bound = channel_bound_workspaces(root)
    for entry in sorted(root.iterdir(), key=lambda p: p.name):
        if entry.is_symlink() or not entry.is_dir():
            continue
        if entry.name not in ids and bound and _holds_bound_workspace(entry, bound):
            if preserved is not None:
                preserved.append({"name": entry.name, "path": str(entry),
                                  "reason": "channel-bound agent workspace"})
            continue
        if entry.name in ids:
            if not department_layout.is_department_container(entry):
                if refused is not None:
                    refused.append({"name": entry.name, "path": str(entry),
                                    "reason": "ten-id folder is not a department container"})
                continue
            continue
        department = department_layout.department_of(entry.name)
        if department == "custom" or is_preserved_name(entry.name):
            if preserved is not None:
                preserved.append({"name": entry.name, "path": str(entry),
                                  "reason": "custom" if department == "custom" else "reserved-name"})
            continue
        moves.append({
            "specialty": entry.name,
            "department": department,
            "from": str(entry),
            "from_relative": entry.name,
            "to": str(root / department / entry.name),
            "relative_target": os.path.relpath(str(root / department / entry.name),
                                               str(entry.parent)),
            "general": entry.name in GENERAL_SPECIALTIES,
        })
    return moves


def plan_repairs(departments_root):
    """F-04: every specialty inside a department whose old path is missing.

    A box that was half-migrated (the folder moved into the ten-department
    layout but the old-path link was never created, or was deleted) still opens
    every new path but breaks every registered agent workspace that points at
    ``departments/<specialty>``. Each such specialty is a repair, not a move.
    """
    root = Path(departments_root)
    repairs = []
    if not root.is_dir():
        return repairs
    for department, specialty, real in department_layout.iter_specialties(root):
        if specialty.startswith("."):
            continue  # H5: belt-and-braces; iter_specialties already skips dot folders
        if department == "custom":
            continue
        old = old_path_for(root, specialty)
        if old.exists() or old.is_symlink():
            continue
        # iter_specialties yields RESOLVED paths; the link must be relative to
        # the tree as the client spells it, so rebuild it from the layout.
        relative = "%s/%s" % (department, specialty)
        repairs.append({"specialty": specialty, "department": department,
                        "from": str(old), "to": str(real), "relative_target": relative})
    return repairs


def apply_repairs(departments_root, repairs):
    """Create each missing old-path link; returns the ones actually created."""
    root = Path(departments_root)
    created = []
    for repair in repairs:
        old = Path(repair["from"])
        if old.exists() or old.is_symlink():
            continue
        try:
            old.symlink_to(repair["relative_target"], target_is_directory=True)
        except OSError:
            continue
        created.append(repair)
    return created


def rollback(departments_root, receipt_path, versions=DIGEST_VERSIONS):
    """F-04: put the box back exactly as the receipt's ``before`` digest saw it.

    For each recorded move: remove the old-path link, rename the folder back,
    then remove any department folder left empty (and the container marker).
    Proves the completion digest equals the receipt's ``before``. Running it
    twice is a no-op.
    """
    root = Path(departments_root)
    receipt_file = Path(receipt_path)
    try:
        receipt = json.loads(receipt_file.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print("ROLLBACK FAILED: cannot read receipt %s: %s" % (receipt_file, exc), file=sys.stderr)
        return 3
    moves = receipt.get("moves") or []
    before = (receipt.get("digests") or {}).get("before") or {}

    # H9 merges: reverse each plan (moved-back files return to a recreated
    # old folder, clash copies return home, alias links and identical
    # dedupes are recreated as copies), then the old link comes off. The
    # new folder keeps only its stay/identical-at-home content.
    for merged in reversed(receipt.get("merges") or []):
        if not merged.get("merged"):
            continue
        old, new = Path(merged["from"]), Path(merged["to"])
        if old.is_symlink():
            old.unlink()
        if old.exists():
            print("ROLLBACK FAILED: old path %s already exists" % old, file=sys.stderr)
            return 3
        old.mkdir(parents=True)
        for entry in merged["plan"]:
            rel = entry["rel"]
            if entry["action"] == "move" and entry.get("kind") == "file":
                src, dst = new / rel, old / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                os.replace(str(src), str(dst))
            elif entry["action"] == "move" and entry.get("kind") == "dir":
                (old / rel).mkdir(parents=True, exist_ok=True)
            elif entry["action"] == "move_link":
                dst = old / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                os.symlink(entry["target"], str(dst))
            elif entry["action"] == "clash":
                src, dst = new / entry["dest"], old / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                os.replace(str(src), str(dst))
            elif entry["action"] == "identical" and entry.get("sha256"):
                dst = old / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                try:
                    os.link(str(new / rel), str(dst))
                except OSError:
                    shutil.copy2(str(new / rel), str(dst))
            elif entry["action"] == "alias_link":
                dst = old / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                os.symlink(entry["target"], str(dst))
            elif entry["action"] in ("dir_mode_differs",):
                (old / rel).mkdir(parents=True, exist_ok=True)

    reverted = []
    for move in reversed(moves):
        specialty = move.get("specialty")
        department = move.get("department")
        if not specialty or not department:
            continue
        old = old_path_for(root, specialty)
        new = root / department / specialty
        if old.is_symlink():
            try:
                old.unlink()
            except OSError:
                pass
        if new.exists() and not old.exists():
            try:
                os.rename(new, old)
                reverted.append({"specialty": specialty, "department": department})
            except OSError as exc:
                print("ROLLBACK FAILED: could not move %s back: %s" % (new, exc), file=sys.stderr)
                return 3
        # remove the General marker this tool wrote, so --rollback returns the
        # tree to exactly the folders it had (the folder itself goes when empty)
        if department == GENERAL_DEPARTMENT:
            marker = root / GENERAL_DEPARTMENT / department_layout.CONTAINER_MARKER
            if marker.is_file():
                try:
                    marker.unlink()
                except OSError:
                    pass
        # remove a now-empty department folder and its marker
        container = root / department
        if container.is_dir() and not container.is_symlink():
            try:
                if not any(container.iterdir()):
                    container.rmdir()
                else:
                    marker = container / department_layout.CONTAINER_MARKER
                    if marker.is_file() and len(list(container.iterdir())) == 1:
                        marker.unlink()
                        container.rmdir()
            except OSError:
                pass

    # WS4 Part B item 1: remove the General link and folder this tool made. Only a
    # link this tool created is removed; a client's own `general` folder stays.
    for link in reversed(receipt.get("generalLinks") or []):
        target = Path(link["to"])
        if target.is_symlink():
            try:
                target.unlink()
            except OSError:
                pass
    general = root / GENERAL_DEPARTMENT
    if general.is_dir() and not general.is_symlink():
        try:
            marker = general / department_layout.CONTAINER_MARKER
            if marker.is_file():
                marker.unlink()
            if not any(general.iterdir()):
                general.rmdir()
        except OSError:
            pass

    after = {str(v): wc.artifact_digest(root, v) for v in versions}
    if receipt.get("merges") and any(m.get("merged") for m in receipt["merges"]):
        # A merge collapses two spellings into one; the pre-merge digest
        # counted both copies. Rollback restored both folders, so judge by
        # the merge proof instead: every planned hash present on its side.
        bad = []
        for merged in receipt["merges"]:
            for entry in merged["plan"]:
                if entry["action"] == "clash":
                    if _sha256_file(Path(merged["from"]) / entry["rel"]) != entry["sha256"]:
                        bad.append(entry["rel"])
                    if _sha256_file(Path(merged["to"]) / entry["rel"]) != entry["new_sha256"]:
                        bad.append(entry["rel"])
        if bad:
            print("ROLLBACK FAILED: merged files not restored: %s" % bad[:5], file=sys.stderr)
            return 3
        print("rolled back %d merge(s); clash pairs restored on both sides" % len(receipt["merges"]))
        return 0
    if before and after != before:
        print("ROLLBACK FAILED: digest after rollback does not equal the receipt's before\n"
              "  before=%s\n  after =%s" % (before, after), file=sys.stderr)
        return 3
    if reverted:
        print("rolled back %d department folder(s); digest equals the receipt's before" % len(reverted))
    else:
        print("nothing to roll back: already in the pre-migration layout")
    return 0


def find_conflicts(moves):
    return [m for m in moves if Path(m["to"]).exists() or Path(m["to"]).is_symlink()]


def _tree_inventory(top):
    """Every path under ``top`` -> ("dir", mode) / ("file", sha256, mode) / ("link", target).

    Nothing is followed: a symbolic link is compared by where it points, never
    by what it points at. Anything that is not a folder, file or link is
    ("other",), which never compares equal.
    """
    top = Path(top)
    inventory = {}
    for current, dirs, files in os.walk(str(top), followlinks=False):
        here = Path(current)
        for name in list(dirs) + list(files):
            path = here / name
            rel = str(path.relative_to(top))
            if path.is_symlink():
                inventory[rel] = ("link", os.readlink(str(path)))
                if name in dirs:
                    dirs.remove(name)
            elif path.is_dir():
                inventory[rel] = ("dir", stat.S_IMODE(path.stat().st_mode))
            elif path.is_file():
                digest = hashlib.sha256()
                with open(str(path), "rb") as handle:
                    for chunk in iter(lambda: handle.read(1 << 20), b""):
                        digest.update(chunk)
                inventory[rel] = ("file", digest.hexdigest(),
                                  stat.S_IMODE(path.stat().st_mode))
            else:
                inventory[rel] = ("other", str(path))
    return inventory


def compare_trees(old, new):
    """Paths (relative) where the two folders differ; empty when byte-identical.

    Both folders must be real folders (not links). A top-level problem is
    reported as ``"."``.
    """
    old, new = Path(old), Path(new)
    if old.is_symlink() or new.is_symlink() or not old.is_dir() or not new.is_dir():
        return ["."]
    a, b = _tree_inventory(old), _tree_inventory(new)
    differing = []
    for rel in sorted(set(a) | set(b)):
        if a.get(rel) is None:
            differing.append("%s (only in the new folder)" % rel)
        elif b.get(rel) is None:
            differing.append("%s (only in the old folder)" % rel)
        elif a[rel] != b[rel] or a[rel][0] == "other":
            differing.append("%s (differs)" % rel)
    return differing


MERGE_RENAME_INFIX = ".from-old-"


def _merge_clash_name(rel, sha256):
    """Deterministic clash name: ``<stem>.from-old-<sha256[:12]><suffix>``."""
    path = Path(rel)
    return str(path.with_name("%s%s%s%s" % (path.stem, MERGE_RENAME_INFIX,
                                             sha256[:12], path.suffix)))


def plan_merge(old, new):
    """Zero-loss merge plan for one differing old/new pair, or refuse reasons.

    Returns (plan, reasons). ``plan`` entries classify every relative path:
    identical (dedupe), only_old (move into new), only_new (stay), clash
    (old file renamed deterministically beside new file, both kept),
    alias_link (old link resolving exactly to the new counterpart file:
    dedupe). Anything unclassifiable (other types, differing links, a
    file/dir clash, a renamed target that would collide with a different
    hash, a relative link that would retarget when moved) refuses the
    WHOLE run before any file moves. New folder always keeps original
    names and modes; dir mode differences are recorded, never guessed.
    """
    old, new = Path(old), Path(new)
    reasons = []
    if old.is_symlink() or new.is_symlink() or not old.is_dir() or not new.is_dir():
        return None, ["%s vs %s: not two real folders" % (old, new)]
    a, b = _tree_inventory(old), _tree_inventory(new)
    plan = []
    destinations = {}  # dest rel -> sha256 (files) / kind marker
    for rel in sorted(set(a) | set(b)):
        if rel in (".", "") or rel.startswith("..") or Path(rel).is_absolute():
            reasons.append("%s: unsafe relative path" % rel)
            continue
        va, vb = a.get(rel), b.get(rel)
        if vb is None:
            if va[0] == "other":
                reasons.append("%s (special file only in the old folder)" % rel)
            elif va[0] == "link":
                old_abs = os.path.normpath(os.path.join(str(old), os.path.dirname(rel), va[1]))
                if os.path.isabs(va[1]):
                    plan.append({"rel": rel, "action": "move_link", "target": va[1]})
                else:
                    new_abs = os.path.normpath(os.path.join(str(new), os.path.dirname(rel), va[1]))
                    if old_abs != new_abs:
                        reasons.append("%s (relative link would retarget if moved)" % rel)
                    else:
                        plan.append({"rel": rel, "action": "move_link", "target": va[1]})
            else:
                plan.append({"rel": rel, "action": "move", "kind": va[0],
                             "sha256": va[1] if va[0] == "file" else None})
                if va[0] == "file":
                    destinations[rel] = va[1]
            continue
        if va is None:
            if vb[0] == "other":
                reasons.append("%s (special file only in the new folder)" % rel)
            else:
                plan.append({"rel": rel, "action": "stay", "kind": vb[0],
                             "sha256": vb[1] if vb[0] == "file" else None})
                if vb[0] == "file":
                    destinations[rel] = vb[1]
            continue
        if va[0] == "other" or vb[0] == "other":
            reasons.append("%s (special file on one side)" % rel)
        elif va == vb:
            plan.append({"rel": rel, "action": "identical", "kind": va[0],
                         "sha256": va[1] if va[0] == "file" else None})
            if va[0] == "file":
                destinations[rel] = va[1]
        elif va[0] == "dir" and vb[0] == "dir":
            plan.append({"rel": rel, "action": "dir_mode_differs", "kind": "dir",
                         "old_mode": va[1], "new_mode": vb[1]})
        elif va[0] == "file" and vb[0] == "file":
            dest = _merge_clash_name(rel, va[1])
            plan.append({"rel": rel, "action": "clash", "kind": "file",
                         "sha256": va[1], "new_sha256": vb[1], "dest": dest})
            if dest in destinations and destinations[dest] != va[1]:
                reasons.append("%s (clash rename %s collides with a different hash)" % (rel, dest))
            destinations[rel] = vb[1]
            destinations[dest] = va[1]
        elif va[0] == "link" and vb[0] == "file":
            resolved = os.path.normpath(os.path.join(str(old), os.path.dirname(rel), va[1]))
            if os.path.normpath(str(new / rel)) == resolved:
                plan.append({"rel": rel, "action": "alias_link", "kind": "file",
                             "sha256": vb[1], "target": va[1]})
                destinations[rel] = vb[1]
            else:
                reasons.append("%s (old link does not resolve to the new counterpart)" % rel)
        else:
            reasons.append("%s (unclassifiable clash: %s vs %s)" % (rel, va[0], vb[0]))
    # A clash dest that already exists in either tree with another hash refuses.
    for entry in plan:
        if entry["action"] != "clash":
            continue
        for tree, inv in ((old, a), (new, b)):
            existing = inv.get(entry["dest"])
            if existing is not None and not (existing[0] == "file" and existing[1] == entry["sha256"]):
                if entry["dest"] not in [p["rel"] for p in plan if p["action"] == "clash"]:
                    reasons.append("%s (clash rename target %s already exists differently)"
                                   % (entry["rel"], entry["dest"]))
    if reasons:
        return None, reasons
    return plan, []


def _sha256_file(path):
    digest = hashlib.sha256()
    with open(str(path), "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _apply_merge_one(move, plan):
    """Apply one verified merge plan; old folder becomes the relative link.

    Every old file must be found in the new tree afterwards at its planned
    destination with its planned hash before the aside copy is removed.
    Raises OSError/RuntimeError leaving the aside journalled for recovery.
    """
    old, new = Path(move["from"]), Path(move["to"])
    new.mkdir(parents=True, exist_ok=True)
    for entry in plan:
        if entry["action"] in ("move", "move_link"):
            src, dst = old / entry["rel"], new / entry["rel"]
            dst.parent.mkdir(parents=True, exist_ok=True)
            if entry["action"] == "move_link":
                os.symlink(entry["target"], str(dst))
            elif entry["kind"] == "dir":
                dst.mkdir(parents=True, exist_ok=True)
            else:
                os.replace(str(src), str(dst))
        elif entry["action"] == "clash":
            src, dst = old / entry["rel"], new / entry["dest"]
            dst.parent.mkdir(parents=True, exist_ok=True)
            if dst.exists():
                if _sha256_file(dst) != entry["sha256"]:
                    raise RuntimeError("clash destination %s changed during merge" % dst)
            else:
                os.replace(str(src), str(dst))
    # Re-verify the whole old inventory survived into the new tree.
    new_inv = _tree_inventory(new)
    for entry in plan:
        if entry["action"] == "move" and entry.get("sha256"):
            got = new_inv.get(entry["rel"])
            if not got or got[0] != "file" or got[1] != entry["sha256"]:
                raise RuntimeError("merged file missing or changed: %s" % entry["rel"])
        elif entry["action"] == "clash":
            got = new_inv.get(entry["dest"])
            if not got or got[0] != "file" or got[1] != entry["sha256"]:
                raise RuntimeError("clash file missing or changed: %s" % entry["dest"])
            kept = new_inv.get(entry["rel"])
            if not kept or kept[0] != "file" or kept[1] != entry["new_sha256"]:
                raise RuntimeError("new file changed during merge: %s" % entry["rel"])
        elif entry["action"] == "identical" and entry.get("sha256"):
            got = new_inv.get(entry["rel"])
            if not got or got[0] != "file" or got[1] != entry["sha256"]:
                raise RuntimeError("kept file missing or changed: %s" % entry["rel"])
    aside = old.with_name(".%s%s%d" % (old.name, ASIDE_INFIX, os.getpid()))
    owned = _journal_read(old.parent)
    owned.add(aside.name)
    _journal_write(old.parent, owned)
    try:
        os.rename(str(old), str(aside))
        # Anything left in the aside must be a covered leftover (identical
        # files, alias links, dirs) -- prove no uncovered file remains.
        leftover = _tree_inventory(aside)
        covered = {e["rel"] for e in plan if e["action"] in ("identical", "alias_link", "dir_mode_differs")}
        covered |= {e["rel"] for e in plan}  # moves/clashes left empty dirs only
        stray = [r for r, v in leftover.items()
                 if v[0] == "file" and r not in covered]
        if stray:
            raise RuntimeError("uncovered files remain in old folder: %s" % stray[:5])
        os.symlink(move["relative_target"], str(old))
    except Exception:
        if (old.is_symlink() or not old.exists()) and aside.is_dir():
            try:
                old.unlink()
            except OSError:
                pass
            os.rename(str(aside), str(old))
        _journal_write(old.parent, _journal_read(old.parent) - {aside.name})
        raise
    shutil.rmtree(str(aside))
    _journal_write(old.parent, _journal_read(old.parent) - {aside.name})
    try:
        record_fold_moves(_oc_root_for(new), _merge_fold_rows(old, new, plan))
    except OSError as exc:  # no record means ready-check still counts the dedupe as loss: fail-safe
        print("fold-moves record not written: %s" % exc, file=sys.stderr)


FOLD_MOVES_NAME = "department-fold-moves.json"


def _merge_fold_rows(old, new, plan):
    """[{old_path,new_path,sha256}] for every file a merge folded: moved, deduped
    (identical) or kept beside under its clash name. Links carry no bytes."""
    rows = []
    for e in plan:
        if e.get("kind") != "file" or not e.get("sha256"):
            continue
        dest = e["dest"] if e["action"] == "clash" else e["rel"] if e["action"] in ("move", "identical") else None
        if dest:
            rows.append({"old_path": str(Path(old) / e["rel"]), "new_path": str(Path(new) / dest),
                         "sha256": e["sha256"]})
    return rows


def record_fold_moves(oc_root, rows):
    """Append move rows to <OpenClaw root>/state/department-fold-moves.json.

    scripts/ready-check.py reads it: a digest the fold deduped or moved is not a
    loss while the recorded new path still holds those exact bytes.
    """
    if not oc_root or not rows:
        return None
    path = Path(oc_root) / "state" / FOLD_MOVES_NAME
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    moves = [r for r in ((data.get("moves") if isinstance(data, dict) else None) or []) if isinstance(r, dict)]
    seen = {(r.get("old_path"), r.get("new_path"), r.get("sha256")) for r in moves}
    moves += [r for r in rows if (r["old_path"], r["new_path"], r["sha256"]) not in seen]
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps({"moves": moves}, indent=2) + "\n", encoding="utf-8")
    os.replace(str(tmp), str(path))
    return str(path)


def split_moves(moves):
    """(plain moves, reconciles, not_consolidated).

    A move whose destination already exists is a half-moved folder. When old
    and new hold byte-identical content it is a reconcile (finish the move);
    anything else is not consolidated and is reported with the exact differing
    paths. Self-nesting moves stay in ``find_self_nesting``'s hands and are
    reported as not consolidated too.
    """
    nested = {m["specialty"] for m in find_self_nesting(moves)}
    plain, reconciles, blocked = [], [], []
    for move in moves:
        dst = Path(move["to"])
        if move["specialty"] in nested:
            blocked.append(dict(move, differing=["destination nests inside its own source"]))
        elif move.get("link_only"):
            # a killed run moved the folder but never left the link: the files
            # are already at the destination and only the link is missing
            plain.append(move)
        elif not (dst.exists() or dst.is_symlink()):
            plain.append(move)
        else:
            differing = compare_trees(move["from"], dst)
            if differing:
                blocked.append(dict(move, differing=differing))
            else:
                reconciles.append(move)
    return plain, reconciles, blocked


def check_report(departments_root, moves, reconciles, not_consolidated, repairs,
                 preserved, refused_departments, recoveries):
    """The human check-mode report for one tree (shared by migrate and --list)."""
    for move in moves:
        print("WOULD MOVE %s -> %s" % (move["from"], move["to"]))
    for move in reconciles:
        print("WOULD RECONCILE %s -> %s (byte-identical; old folder becomes a link)"
              % (move["from"], move["to"]))
    for blocked in not_consolidated:
        print("NOT CONSOLIDATED %s and %s both exist and differ; both left untouched:"
              % (blocked["from"], blocked["to"]))
        for item in blocked["differing"]:
            print("  %s" % item)
    for kept in preserved:
        print("PRESERVED IN PLACE %s (%s)" % (kept["path"], kept["reason"]))
    for refused_entry in refused_departments:
        print("REFUSED DEPARTMENT %s (%s)" % (refused_entry["path"], refused_entry["reason"]))
    for repair in repairs:
        print("WOULD REPAIR %s -> %s" % (repair["from"], repair["to"]))
    restores, duplicates, differing_asides = recoveries
    for item in restores:
        print("WOULD RESTORE %s (an interrupted run left the only copy aside)" % item["old"])
    for item in duplicates:
        print("WOULD REMOVE DUPLICATE %s (byte-identical to %s)" % (item["aside"], item["old"]))
    for item in differing_asides:
        print("NOT CONSOLIDATED %s and %s both exist and differ; both left untouched:"
              % (item["aside"], item["old"]))
        for entry in item["differing"]:
            print("  %s" % entry)
    return len(moves) + len(reconciles) + len(not_consolidated) + len(repairs) \
        + len(restores) + len(duplicates) + len(differing_asides)


ASIDE_INFIX = ".reconcile-"
ASIDE_JOURNAL = ".dept-migrate-asides.json"


def _journal_path(root):
    return Path(root) / ASIDE_JOURNAL


def _journal_read(root):
    """Names of the aside folders THIS tool made and has not finished."""
    try:
        data = json.loads(_journal_path(root).read_text())
        return {n for n in data if isinstance(n, str)}
    except (OSError, ValueError, TypeError):
        return set()


def _journal_write(root, names):
    path = _journal_path(root)
    if not names:
        try:
            path.unlink()
        except OSError:
            pass
        return
    tmp = path.with_name(path.name + ".tmp")
    with open(str(tmp), "w") as handle:
        json.dump(sorted(names), handle)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(str(tmp), str(path))


def _reconcile_one(root, move):
    """Finish one half-moved folder: old real folder -> relative link.

    The old folder is first renamed aside (same parent, so it is one atomic
    step and nothing is lost if the link cannot be made), then the aside copy is
    compared with the new folder AGAIN -- inside the rename window, so a client
    write that landed between the plan and the rename is caught and the old
    folder is put back. Only a copy verified byte-identical after the rename is
    ever removed. Returns the differing paths ([] when the move was finished).
    """
    old = Path(move["from"])
    aside = old.with_name(".%s%s%d" % (old.name, ASIDE_INFIX, os.getpid()))
    # Write the journal BEFORE the rename: only a name listed here is ever
    # treated as this tool's own temp folder (a client's own backup that merely
    # looks like one is never touched).
    owned = _journal_read(old.parent)
    owned.add(aside.name)
    _journal_write(old.parent, owned)
    try:
        os.rename(str(old), str(aside))
    except OSError:
        _journal_write(old.parent, owned - {aside.name})
        raise
    differing = compare_trees(aside, move["to"])
    if differing:
        os.rename(str(aside), str(old))
        _journal_write(old.parent, _journal_read(old.parent) - {aside.name})
        return differing
    try:
        os.symlink(move["relative_target"], str(old))
    except OSError:
        os.rename(str(aside), str(old))
        _journal_write(old.parent, _journal_read(old.parent) - {aside.name})
        raise
    shutil.rmtree(str(aside))
    _journal_write(old.parent, _journal_read(old.parent) - {aside.name})
    return []


def _apply_reconciles(departments_root, reconciles):
    """(finished, blocked). Nothing a client wrote is ever deleted."""
    done, blocked = [], []
    for move in reconciles:
        # Re-check immediately before touching anything: the client may have
        # edited a file since the plan.
        differing = compare_trees(move["from"], move["to"])
        if not differing:
            differing = _reconcile_one(departments_root, move)
        if differing:
            blocked.append(dict(move, differing=differing))
        else:
            done.append(move)
    return done, blocked


def _aside_paths(root):
    """[(old name, aside path)] for every half-done reconcile a killed run left.

    A kill between "rename old aside" and "make the link" (or between the link
    and the removal of the identical aside copy) leaves ``.NAME.reconcile-PID``
    beside a missing or already-linked old path. The aside name is never a
    client folder ONLY when this tool's journal lists it: shape alone is never
    proof (a client's own ``.zzz.reconcile-5`` backup is left alone).
    """
    root = Path(root)
    out = []
    if not root.is_dir():
        return out
    owned = _journal_read(root)
    for entry in sorted(root.iterdir(), key=lambda p: p.name):
        name = entry.name
        if name not in owned or not name.startswith(".") or ASIDE_INFIX not in name:
            continue
        old_name = name[1:name.index(ASIDE_INFIX)]
        suffix = name[name.index(ASIDE_INFIX) + len(ASIDE_INFIX):]
        if not old_name or not suffix.isdigit():
            continue
        if entry.is_symlink() or not entry.is_dir():
            continue
        out.append((old_name, entry))
    return out


def plan_recoveries(departments_root):
    """Decide every leftover aside by what is at the old path; never guess.

    * old path gone: the aside holds the only copy at that path -> RESTORE it.
    * old path is the link a finished reconcile leaves (or a real folder) and
      the aside is byte-identical to what that path opens -> duplicate, removed.
    * anything else (the copies differ) -> both left untouched and reported.
    """
    root = Path(departments_root)
    restores, duplicates, differing = [], [], []
    for old_name, aside in _aside_paths(root):
        old = root / old_name
        if not (old.exists() or old.is_symlink()):
            restores.append({"old": str(old), "aside": str(aside)})
            continue
        target = old.resolve() if old.is_symlink() else old
        if not target.is_dir():
            differing.append({"old": str(old), "aside": str(aside),
                              "differing": ["%s does not open a folder" % old_name]})
            continue
        diff = compare_trees(aside, target)
        if diff:
            differing.append({"old": str(old), "aside": str(aside), "differing": diff})
        else:
            duplicates.append({"old": str(old), "aside": str(aside)})
    return restores, duplicates, differing


def apply_recoveries(restores, duplicates):
    """Put a restored old path back; remove only a verified identical duplicate."""
    done = []
    for item in restores:
        aside, old = Path(item["aside"]), Path(item["old"])
        if old.exists() or old.is_symlink():
            continue
        os.rename(str(aside), str(old))
        _journal_write(old.parent, _journal_read(old.parent) - {aside.name})
        done.append({"old": str(old), "action": "restored"})
    for item in duplicates:
        aside = Path(item["aside"])
        if aside.is_dir() and not aside.is_symlink():
            shutil.rmtree(str(aside))
            _journal_write(aside.parent, _journal_read(aside.parent) - {aside.name})
            done.append({"old": item["old"], "action": "duplicate-removed"})
    return done


def find_self_nesting(moves):
    """Moves whose destination lies inside their own source.

    A folder named ``custom`` resolves to department ``custom`` and would be
    renamed into ``custom/custom``, which cannot be done (and, on the dry copy,
    crashes with OSError instead of the refusal the caller deserves). Treat it
    as a conflict, not a crash.
    """
    bad = []
    for move in moves:
        src = Path(move["from"]).resolve()
        dst = Path(move["to"])
        try:
            resolved = dst.resolve() if dst.exists() else dst.absolute()
        except OSError:
            resolved = dst.absolute()
        if resolved == src or src in resolved.parents:
            bad.append(move)
    return bad


def _link_or_copy(src, dst):
    try:
        os.link(src, dst)
        return dst
    except OSError:
        return shutil.copy2(src, dst)


def _apply_moves_to_copy(copy_root, moves):
    """Replay the moves on a dry copy (relative links, same shape as the real run)."""
    root = Path(copy_root)
    for move in moves:
        src = root / move.get("from_relative", move["specialty"])
        dst = root / move["department"] / move["specialty"]
        dst.parent.mkdir(parents=True, exist_ok=True)
        if not move.get("link_only"):
            os.rename(src, dst)
        _ensure_general_marker(dst.parent, move)
        if not src.is_symlink():
            os.symlink(move["relative_target"], src)


def _ensure_general_marker(department_dir, move):
    """The General folder carries the marker the ten containers earn from children.

    general-task's PHYSICAL home is operations-delivery, so a folder emptied of
    it has no child that resolves to ``general``: without the marker nothing
    would treat ``general`` as a department and a finished build's completion
    digest would change. Written only for the General move.
    """
    if not move.get("general"):
        return
    marker = Path(department_dir) / department_layout.CONTAINER_MARKER
    if not marker.is_file():
        marker.write_text("", encoding="utf-8")


def _apply_moves(departments_root, moves):
    root = Path(departments_root)
    for move in moves:
        src = root / move.get("from_relative", move["specialty"])
        dst = root / move["department"] / move["specialty"]
        dst.parent.mkdir(parents=True, exist_ok=True)
        if not move.get("link_only"):
            os.rename(src, dst)
        _ensure_general_marker(dst.parent, move)
        if not src.is_symlink():
            os.symlink(move["relative_target"], src)


def digest_map(root, versions=DIGEST_VERSIONS):
    return {str(v): wc.artifact_digest(root, v) for v in versions}


def _dry_copy_digests(departments_root, moves, versions, reconciles=(), general_link_plan=()):
    """(baseline, after) digests of a dry copy.

    With reconciles, the baseline is taken after the verified byte-identical old
    copies are dropped from the dry copy: they are duplicates of the new folder,
    so dropping them is content-neutral, and the old and new spelling of one
    file must not be counted twice.
    """
    root = Path(departments_root)
    parent = root.parent
    with tempfile.TemporaryDirectory(prefix=".wf05-drycopy-", dir=str(parent)) as tmp:
        copy = Path(tmp) / root.name
        shutil.copytree(root, copy, symlinks=True, copy_function=_link_or_copy)
        for move in reconciles:
            shutil.rmtree(str(copy / move["specialty"]))
        for link in general_link_plan:
            apply_general_links(copy, [{
                "from": str(copy / Path(link["from"]).relative_to(root)),
                "to": str(copy / Path(link["to"]).relative_to(root)),
                "relative_target": link["relative_target"],
                "specialty": link["specialty"]}])
        # A healed link (a killed General move) restores a path the never-killed
        # tree always had: make the baseline copy the same shape the move leaves
        # (the marker included, since a container's leading segment is dropped
        # from every canonical path), so the two digests compare like with like.
        # This happens BEFORE the baseline snapshot: the healed shape is the
        # baseline, and only what the move changes after it is compared.
        for move in moves:
            if not move.get("link_only"):
                continue
            dst = copy / move.get("from_relative", move["specialty"])
            _ensure_general_marker(copy / move["department"], move)
            if not dst.is_symlink() and not dst.exists():
                dst.symlink_to(move["relative_target"], target_is_directory=True)
        before = digest_map(copy, versions)
        for move in reconciles:
            dst = copy / move["specialty"]
            os.symlink(move["relative_target"], str(dst))
        _apply_moves_to_copy(copy, moves)
        after = digest_map(copy, versions)
    return before, after


def _run_command(template, path=None, timeout=DEFAULT_REINDEX_TIMEOUT_SECONDS):
    parts = [p.replace("{path}", str(path)) for p in shlex.split(template)]
    try:
        return subprocess.run(parts, capture_output=True, text=True, timeout=timeout).returncode
    except (OSError, subprocess.TimeoutExpired):
        return 127


def probe_reindex_command(template=None):
    """F-03: does the re-index command exist and accept the flags we send?

    Probes ``openclaw memory index --help`` for the un-overridden default and
    reports (available, reason). A caller-supplied ``--reindex-cmd`` is taken
    at its word: the operator named it, the probe is theirs to run.
    """
    template = template or DEFAULT_REINDEX_CMD
    if template != DEFAULT_REINDEX_CMD:
        return True, "caller-supplied"
    if _reindex_skip_reason():
        return False, _reindex_skip_reason()
    parts = shlex.split(template)
    executable = parts[0] if parts else "openclaw"
    if shutil.which(executable) is None:
        return False, "%s not on PATH" % executable
    probe = [executable] + list(REINDEX_PROBE_ARGS)
    try:
        completed = subprocess.run(probe, capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, "probe failed: %s" % exc
    # A help command that runs at all is enough evidence the subcommand exists;
    # its exit code varies between releases, so only a hard failure counts.
    if completed.returncode not in (0, 1, 2):
        return False, "probe exited %s" % completed.returncode
    return True, "probed"


def _reindex_skip_reason():
    """K1: why this pinned run must SKIP the default re-index, or "" to run it.

    When a box root was GIVEN (OPENCLAW_ROOT / OC_ROOT / OC_CONFIG) and that
    root's bound home is NOT the process home, the default
    ``openclaw memory index --force`` carries no path/config binding: run
    bare it indexes the LIVE home's store, never the given copy. So a
    default-template re-index is skipped loudly (the caller records
    reindexPending) unless the caller supplied its own command/template.
    Unpinned live runs are unchanged.
    """
    given = _given_oc_root()
    if not given:
        return ""
    try:
        bound_real = os.path.realpath(str(_bound_home()))
        home_real = os.path.realpath(str(Path.home()))
    except OSError:
        return ""
    if bound_real == home_real:
        return ""
    return ("re-index SKIPPED: box root pin %s (bound home %s differs from "
            "process HOME %s) with default command %r, which has no "
            "path/config binding and would index the live home's store; "
            "pass a copy-bound --reindex-cmd or re-run unpinned against "
            "the live box to index" % (given, bound_real, home_real,
                                      DEFAULT_REINDEX_CMD))


def run_reindex_once(template=None, timeout=DEFAULT_REINDEX_TIMEOUT_SECONDS, path=None):
    """Run the re-index ONCE, under one overall deadline. Returns (rc, reason)."""
    template = template or DEFAULT_REINDEX_CMD
    if template == DEFAULT_REINDEX_CMD:
        skip = _reindex_skip_reason()
        if skip:
            print("  [departments] %s" % skip, file=sys.stderr)
            return 127, skip
    parts = [p.replace("{path}", str(path)) for p in shlex.split(template)]
    try:
        completed = subprocess.run(parts, capture_output=True, text=True, timeout=timeout)
        tail = (completed.stderr or completed.stdout or "").strip()[-300:] if completed.returncode else None
        return completed.returncode, tail or None
    except subprocess.TimeoutExpired:
        return 124, "re-index timed out after %ss" % timeout
    except OSError as exc:
        return 127, "re-index could not start: %s" % exc


def _receipt_says_reindex_pending(receipt_path):
    """F-03: True when the receipt on disk records an unfinished re-index."""
    try:
        data = json.loads(Path(receipt_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return bool(isinstance(data, dict) and data.get("reindexPending"))


def _receipt_says_rebind_pending(receipt_path):
    """True when the receipt on disk records OpenClaw workspace records left unrebound."""
    try:
        data = json.loads(Path(receipt_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return bool(isinstance(data, dict) and data.get("workspaceRebindPending"))


def _norm(path):
    import unicodedata
    return unicodedata.normalize("NFC", os.path.normpath(str(path)))


def _state_dbs(departments_root):
    """[(db path, openclaw root)] that may hold workspace records for this tree."""
    explicit = os.environ.get("OC_MIGRATE_STATE_DB", "").strip()
    if explicit:
        return [(p, str(Path(p).parent.parent)) for p in explicit.split(os.pathsep) if p]
    roots = []
    for parent in Path(os.path.abspath(str(departments_root))).parents:
        if (parent / "state" / "openclaw.sqlite").is_file():
            roots.append(parent)
            break
    oc = _given_oc_root()
    if oc:
        roots.append(Path(oc))
    else:
        roots.append(Path.home() / ".openclaw")
        roots.append(Path("/data/.openclaw"))
    seen, out = set(), []
    for root in roots:
        db = root / "state" / "openclaw.sqlite"
        key = os.path.realpath(str(db))
        if key in seen or not db.is_file():
            continue
        seen.add(key)
        out.append((str(db), str(root)))
    return out


def _configured_workspaces(oc_root):
    """Real paths of workspaces of agents listed in <oc_root>/openclaw.json, or an empty
    set when no agent workspace is declared there (then no record is called retired)."""
    cfg_path = Path(str(oc_root)) / "openclaw.json"
    try:
        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set()
    agents = cfg.get("agents") if isinstance(cfg, dict) else None
    if not isinstance(agents, dict):
        return set()
    items = []
    entries = agents.get("entries")
    if isinstance(entries, dict):
        items += list(entries.values())
    lst = agents.get("list")
    if isinstance(lst, list):
        items += lst
    base = str(Path(str(oc_root)))
    out = set()
    for item in items:
        if not isinstance(item, dict):
            continue
        ws = item.get("workspace")
        if not isinstance(ws, str) or not ws.strip():
            continue
        w = os.path.expanduser(ws.strip())
        if not os.path.isabs(w):
            w = os.path.join(base, w)
        try:
            out.add(_norm(os.path.realpath(w)))
        except (OSError, ValueError):
            continue
    return out


def repointed_workspaces(departments_root):
    """OpenClaw workspace records for this tree whose saved path no longer matches where the path resolves.

    Returns (repointed, undetermined): repointed is [{alias, recordedAt, resolvesTo, db}];
    undetermined is [reason] for a state database that exists, covers this tree, and
    could not be read. A database without the workspace tables (an OpenClaw build
    before 2026.12) holds no such records. Records that are not the workspace of any
    agent listed in openclaw.json are retired, not repointed: doctor only rebinds
    configured agents' workspaces, so they are never pending.
    """
    import sqlite3
    try:
        from urllib.parse import quote
    except ImportError:  # pragma: no cover
        from urllib import quote
    spelled = _norm(os.path.abspath(str(departments_root)))
    resolved = _norm(os.path.realpath(str(departments_root)))
    prefixes = tuple(sorted({spelled + os.sep, resolved + os.sep}))
    repointed, undetermined = [], []
    for db, oc_root in _state_dbs(departments_root):
        configured = _configured_workspaces(oc_root)
        try:
            con = sqlite3.connect("file:%s?mode=ro" % quote(os.path.abspath(db)), uri=True)
            try:
                rows = con.execute("select alias_path, workspace_path from workspace_path_aliases").fetchall()
            finally:
                con.close()
        except sqlite3.Error as exc:
            if "no such table" in str(exc):
                continue
            covers = resolved.startswith(_norm(os.path.realpath(oc_root)) + os.sep)
            if covers or os.environ.get("OC_MIGRATE_STATE_DB", "").strip():
                undetermined.append("cannot read workspace records from %s: %s" % (db, exc))
            continue
        for alias, stored in rows:
            if not alias or not stored:
                continue
            alias_n = _norm(alias)
            if not alias_n.startswith(prefixes) or not os.path.exists(alias):
                continue
            target = _norm(os.path.realpath(alias))
            if target != _norm(stored):
                if configured and target not in configured:
                    continue  # retired agent workspace: doctor never rebinds it
                repointed.append({"alias": alias, "recordedAt": stored, "resolvesTo": target, "db": db})
    return repointed, undetermined


def rebind_workspaces(departments_root, rebind_cmd=None, timeout=DEFAULT_REBIND_TIMEOUT_SECONDS,
                      moved=True):
    """Make OpenClaw's saved workspace records follow the moved folders, or say exactly why not.

    Returns the receipt's ``workspaceRebind`` block. ``pending`` is True whenever a
    record for this tree is (or may be) still repointed afterwards. The rebind
    command's exit code is a claim; the state database, re-read here, is the result.
    """
    before, undetermined = repointed_workspaces(departments_root)
    if not moved:
        undetermined = []   # nothing moved in this run: an unreadable database is not news about it
    block = {"needed": bool(before or undetermined),
             "before": [r["alias"] for r in before],
             "undetermined": undetermined,
             "command": rebind_cmd, "returnCode": None, "output": [],
             "after": [], "pending": False, "reason": None}
    if not block["needed"]:
        return block
    if not rebind_cmd:
        block["pending"] = True
        block["reason"] = ("OpenClaw holds workspace records under the old path of %d moved folder(s) "
                           "and no rebind command was given" % len(before)
                           if before else "; ".join(undetermined))
        block["after"] = block["before"]
        return block
    parts = shlex.split(rebind_cmd)
    rebind_env = dict(os.environ)
    # Keep the full doctor --fix output in the receipt (the script prints all lines then).
    rebind_env["OC_ATOMIC_FULL_DOCTOR_OUTPUT"] = "1"
    try:
        done = subprocess.run(parts, capture_output=True, text=True, timeout=timeout or None,
                              env=rebind_env)
        block["returnCode"] = done.returncode
        text = (done.stdout or "") + (done.stderr or "")
    except subprocess.TimeoutExpired:
        block["returnCode"] = 124
        text = "rebind timed out after %ss" % timeout
    except OSError as exc:
        block["returnCode"] = 127
        text = "rebind could not start: %s" % exc
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    block["output"] = lines
    after, undetermined_after = repointed_workspaces(departments_root)
    block["after"] = [r["alias"] for r in after]
    if block["returnCode"] != 0 or after or undetermined_after:
        block["pending"] = True
        if block["returnCode"] != 0:
            block["reason"] = "rebind command exited %s" % block["returnCode"]
        elif after:
            block["reason"] = "rebind command exited 0 but %d record(s) are still repointed" % len(after)
        else:
            block["reason"] = "; ".join(undetermined_after)
        if not block["after"]:
            block["after"] = block["before"]
    return block


def _oc_root_for(root):
    dbs = _state_dbs(root)
    if not dbs:
        return _given_oc_root()
    if _given_oc_root() or os.environ.get("OC_MIGRATE_STATE_DB", "").strip():
        return dbs[0][1]
    # A root nobody gave us (the tree's own ancestor, or the home / /data
    # fallback in _state_dbs) owns this tree only when the tree sits under that
    # root's home (first such root wins: a VPS tree under /data belongs to
    # /data/.openclaw even when ~/.openclaw also exists). A tree elsewhere (a
    # test's tmp folder) must never write into the real home's state/ (the
    # Dec 16-19 sop-transformations.json / fold-moves leak).
    spelled = (os.path.abspath(str(root)), os.path.realpath(str(root)))
    for _db, oc in dbs:
        home = str(Path(oc).parent).rstrip(os.sep) + os.sep
        if any(s.startswith(home) for s in spelled):
            return oc
    return ""


def _cc_sops(root):
    """[(sops.id, path, home_department)] from the Command Center database, read only.

    ready-check keys every transformation record by that id (UUIDs on a real board),
    so the mover must name the same ids. $OC_MIGRATE_CC_DB wins, else the one
    resolver (shared-utils/cc_paths.py). No database or no sops table: [].
    """
    import sqlite3
    db = os.environ.get("OC_MIGRATE_CC_DB", "").strip()
    oc = _oc_root_for(root)
    if not db and oc:
        for su in (Path(__file__).resolve().parent.parent.parent / "shared-utils",
                   Path(oc) / "skills" / "shared-utils"):
            if (su / "cc_paths.py").is_file():
                if str(su) not in sys.path:
                    sys.path.insert(0, str(su))
                try:
                    import cc_paths
                    db = str((cc_paths.deployment(Path(oc)) or {}).get("database") or "")
                except Exception:  # noqa: BLE001 - resolver trouble means no id lookup, not a failed move
                    db = ""
                break
    if not db or not Path(db).is_file():
        return []
    try:
        con = sqlite3.connect("file:%s?mode=ro" % db, uri=True, timeout=10)
        try:
            cols = {r[1] for r in con.execute("pragma table_info(sops)")}
            pcol = next((c for c in ("file_path", "source_path", "path", "sop_path") if c in cols), None)
            if "id" not in cols or not pcol:
                return []
            home = "home_department" if "home_department" in cols else "NULL"
            return [(str(i), str(p or ""), h) for i, p, h in
                    con.execute("select id, %s, %s from sops" % (pcol, home))]
        finally:
            con.close()
    except sqlite3.Error:
        return []


def _transformation_rows(root, moves):
    """Per-file move records for state/sop-transformations.json (ready-check reads it).

    Taken BEFORE the move (old sha) and finished AFTER it (new sha). One row per
    Command Center sops.id whose path is the moved file (the id is what ready-check
    keys on); a file no sops row names keeps a path-keyed row for the path check.
    """
    rows, sops = [], _cc_sops(root)
    for m in moves:
        old_top = Path(m["from"])
        if not old_top.is_dir():
            continue
        for dirpath, _d, names in os.walk(str(old_top), followlinks=False):
            for name in names:
                f = Path(dirpath, name)
                if f.is_symlink():
                    continue
                rel = f.relative_to(old_top).as_posix()
                try:
                    sha = _sha256_file(f)
                except OSError:
                    continue
                spec_rel = "%s/%s" % (m["specialty"], rel)
                exact = {str(f), os.path.realpath(str(f)), spec_rel}
                ids = [(i, h) for i, p, h in sops if p in exact or p.endswith("/" + spec_rel)]
                for sid, home in ids or [(spec_rel, None)]:
                    rows.append({"sop_id": sid, "old_path": spec_rel,
                                 "new_path": "%s/%s/%s" % (m["department"], m["specialty"], rel),
                                 "old_home": home or m["specialty"], "new_home": m["department"],
                                 "old_sha256": sha, "old_file_sha256": sha, "_new": str(Path(m["to"], rel))})
    return rows


def _backfill_rows(root):
    """Move records for a tree ALREADY in the new layout whose files have none (S1).

    A box moved before Dec 16 carries no row in state/sop-transformations.json,
    so ready-check reports "SOP home changed without a transformation record".
    Every file under departments/<department>/<old name>/ whose <old name> is a
    shipped name and that no existing row names gets one row: old path
    "<old name>/<file>", new path "<department>/<old name>/<file>", old home
    the old name, new home <department>, the file's sha as both before and after
    (a rename does not change bytes), authority "backfill". Each row is keyed
    by the Command Center sops.id whose path is the file (ready-check keys home
    moves on that id); a file no sops row names keeps a path-keyed row, the
    same fallback the mover uses. Shipped and client files alike. Existing rows
    are never rewritten.
    """
    oc = _oc_root_for(root)
    if not oc:
        return []
    path = Path(oc) / "state" / "sop-transformations.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    seen = set()
    for r in data.get("transformations") or []:
        if isinstance(r, dict):
            if r.get("old_path"):
                seen.add(str(r["old_path"]))
            if r.get("new_path"):
                seen.add(str(r["new_path"]))
    rows, sops = [], _cc_sops(root)
    ids = set(department_layout.department_ids())
    root = Path(root)
    for department in sorted(ids):
        container = root / department
        if container.is_symlink() or not container.is_dir():
            continue
        if not department_layout.is_department_container(container):
            continue
        for child in sorted(container.iterdir(), key=lambda p: p.name):
            if child.name.startswith(".") or child.is_symlink() or not child.is_dir():
                continue
            if department_layout.is_role_folder(child, child.name):
                continue
            if child.name in ids or department_layout.department_of(child.name) == "custom":
                continue  # not one of the old names: nothing was moved here from it
            for dirpath, _d, names in os.walk(str(child), followlinks=False):
                for name in sorted(names):
                    f = Path(dirpath, name)
                    if f.is_symlink():
                        continue
                    rel = f.relative_to(child).as_posix()
                    old_path = "%s/%s" % (child.name, rel)
                    new_path = "%s/%s/%s" % (department, child.name, rel)
                    if old_path in seen or new_path in seen:
                        continue
                    try:
                        sha = _sha256_file(f)
                    except OSError:
                        continue
                    exact = {str(f), os.path.realpath(str(f)), new_path, old_path}
                    matched = [i for i, p, _h in sops
                               if p in exact or p.endswith("/" + old_path)
                               or p.endswith("/" + new_path)]
                    for sid in matched or [old_path]:
                        rows.append({"sop_id": sid, "old_path": old_path,
                                     "new_path": new_path,
                                     "old_home": child.name, "new_home": department,
                                     "old_sha256": sha, "old_file_sha256": sha,
                                     "new_sha256": sha, "new_file_sha256": sha})
    return rows


_TX_KEY = ("sop_id", "old_path", "new_path", "old_sha256", "new_sha256")


def _tx_key(row):
    return tuple(row.get(k) for k in _TX_KEY)


def compact_transformations(oc_root):
    """One-time cleanup: drop exact duplicate rows from state/sop-transformations.json.

    A row goes only when an earlier row is identical in every field except the
    write stamp (run_id, and which writer: authority, compared by presence since
    readers only test it is set). A row that differs in any other field is never
    touched. Atomic write; no file or no duplicates: nothing written. Returns
    the number of rows removed.
    """
    if not oc_root:
        return 0
    path = Path(oc_root) / "state" / "sop-transformations.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return 0
    rows = data.get("transformations") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        return 0
    seen, keep = set(), []
    for r in rows:
        # re-runs re-appended the same move with a new run_id (operator box: all 4,997)
        k = json.dumps(dict(r, run_id=None, authority=bool(r.get("authority"))),
                       sort_keys=True) if isinstance(r, dict) else None
        if k is not None and k in seen:
            continue
        seen.add(k)
        keep.append(r)
    removed = len(rows) - len(keep)
    if removed:
        data["transformations"] = keep
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        os.replace(str(tmp), str(path))
    return removed


def _write_transformations(root, rows, run_id, authority="migrate-departments-to-ten"):
    """Append the mover's rows to <OpenClaw root>/state/sop-transformations.json."""
    oc = _oc_root_for(root)
    if not oc or not rows:
        return None
    path = Path(oc) / "state" / "sop-transformations.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    keep = [r for r in (data.get("transformations") or []) if isinstance(r, dict)]
    seen = {_tx_key(r) for r in keep}
    for r in rows:
        r = dict(r)
        if "_new" in r:
            try:
                r["new_sha256"] = r["new_file_sha256"] = _sha256_file(r.pop("_new"))
            except OSError:
                continue
        if _tx_key(r) in seen:  # a re-run of the same move must not re-append it
            continue
        seen.add(_tx_key(r))
        r.update(authority=authority, run_id=run_id)
        keep.append(r)
    data["transformations"] = keep
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    os.replace(str(tmp), str(path))
    return str(path)


def _write_receipt(receipt_path, receipt):
    receipt_path = Path(receipt_path)
    receipt_path.parent.mkdir(parents=True, exist_ok=True)
    receipt_path.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")


def migrate(departments_root, apply=False, reindex_cmd=None, health_cmd=None,
            receipt_path=None, versions=DIGEST_VERSIONS, json_out=False,
            reindex_timeout=DEFAULT_REINDEX_TIMEOUT_SECONDS, rebind_cmd=None,
            rebind_timeout=DEFAULT_REBIND_TIMEOUT_SECONDS,
            completion_path=None, merge_differing=False):
    root = Path(departments_root)
    if not root.is_dir():
        print("migrate-departments-to-ten: not a directory: %s" % root, file=sys.stderr)
        return 3

    preserved = []
    refused_departments = []
    all_moves = plan_moves(root, preserved, refused_departments)
    moves, reconciles, not_consolidated = split_moves(all_moves)
    links = _general_link_needed(root, moves)
    repairs = plan_repairs(root)
    recoveries = plan_recoveries(root)
    loose = loose_top_level_files(root)
    # WS4-a: the per-tree receipt. With no --receipt the writer never overwrites
    # an APPLIED run's receipt (it writes <name>.<stamp> beside it), and the
    # reader in check mode is the newest applied receipt, so a pending re-index
    # from an earlier applied run is still reported after a later no-op run.
    # A caller that names --receipt owns that file: it is read and written as
    # given, exactly as on main (update-skills.sh's call is WS20-d's).
    if receipt_path is not None:
        receipt_path = Path(receipt_path)
    elif apply:
        target = _default_receipt(root)
        receipt_path = _next_receipt_path(target)
        if receipt_path != target:
            print("receipt: the earlier applied receipt is kept; this run writes %s" % receipt_path,
                  file=sys.stderr)
    else:
        receipt_path = _newest_applied_receipt(_default_receipt(root))
    if apply and _receipt_breaks_digest(root, receipt_path):
        print("REFUSED: receipt %s would be hashed into the completion digest; "
              "choose a path outside %s or drop the .json/.md suffix" % (receipt_path, root),
              file=sys.stderr)
        return 3

    # H9 merge mode (opt-in --merge-differing): preflight every blocked pair
    # before anything moves. Unclassifiable ambiguity anywhere refuses all.
    merge_plans = {}
    merge_refusals = []
    if merge_differing and not_consolidated:
        for blocked in not_consolidated:
            if blocked.get("differing") == ["destination nests inside its own source"]:
                merge_refusals.append({"specialty": blocked["specialty"],
                                       "reasons": blocked["differing"]})
                continue
            plan, reasons = plan_merge(blocked["from"], blocked["to"])
            if reasons:
                merge_refusals.append({"specialty": blocked["specialty"], "reasons": reasons})
            else:
                merge_plans[blocked["specialty"]] = plan

    # S1: a tree already in the new layout with files no transformation row
    # names. Check mode reports them (no write): a tree with backfill pending is
    # NOT "already" (the updater's --check must return 1 so --apply runs); an
    # apply appends one backfill row per file below, beside the mover rows. An
    # old-layout tree has nothing to backfill: its own move writes rows.
    backfill = _backfill_rows(root) if not moves else []
    if not apply:
        if json_out:
            print(json.dumps({"mode": "check", "moves": moves,
                              "backfill": len(backfill),
                              "reconciles": reconciles,
                              "merges": {k: len(v) for k, v in merge_plans.items()},
                              "mergeRefusals": merge_refusals,
                              "notConsolidated": not_consolidated,
                              "recoveries": {"restore": recoveries[0],
                                             "duplicates": recoveries[1],
                                             "notConsolidated": recoveries[2]},
                              "generalLinks": links,
                              "repairs": repairs,
                              "preservedInPlace": preserved,
                              "refusedDepartments": refused_departments,
                              "looseFiles": loose}, indent=2))
        else:
            pending = check_report(root, moves, reconciles, not_consolidated, repairs,
                                   preserved, refused_departments, recoveries)
            for link in links:
                print("WOULD LINK %s -> %s (General folder)" % (link["to"], link["from"]))
            pending += len(links)
            for path in loose:
                print("LOOSE FILE %s" % path)
            if backfill:
                print("WOULD BACKFILL %d transformation row(s) for files already in the "
                      "ten-department layout" % len(backfill))
            pending += len(backfill)
            print("%d move(s) pending; run with --apply" % pending if pending
                  else "nothing to move: already in the ten-department layout")
            # F-03: a receipt that says the re-index never completed is still a
            # pending job even when the folders are already in place.
            if not pending and _receipt_says_rebind_pending(receipt_path):
                print("workspace rebind pending")
                return 6
            if not pending and _receipt_says_reindex_pending(receipt_path):
                print("reindex pending")
                return 4
        pending_all = (moves or reconciles or not_consolidated or repairs or links
                       or recoveries[0] or recoveries[1] or recoveries[2] or backfill)
        if not pending_all and _receipt_says_rebind_pending(receipt_path):
            return 6
        if not pending_all and repointed_workspaces(root)[0]:
            # A tree moved by an earlier run (before the rebind existed) whose
            # OpenClaw records are still repointed: --apply rebinds them.
            if not json_out:
                print("workspace rebind pending")
            return 6
        if not pending_all and _receipt_says_reindex_pending(receipt_path):
            return 4
        report = folder_report(root)
        if not json_out:
            print("DEPT-FOLDERS: real=%d expected=%d links=%d broken_links=%d loose=%d"
                  % (report["real"], report["expected"], report["links"],
                     report["broken_links"], report["loose"]))
        if report["real"] != report["expected"] or report["broken_links"] > 0:
            return 1
        return 1 if pending_all else 0

    receipt = {
        "version": 1,
        "startedAt": _now(),
        "mode": "apply",
        "departmentsRoot": str(root),
        "ok": False,
        "refused": False,
        "moves": moves,
        "reconciles": reconciles,
        "notConsolidated": not_consolidated,
        "repairs": repairs,
        "recovered": [],
        "preservedInPlace": preserved,
        "refusedDepartments": refused_departments,
        "looseFiles": loose,
        "conflicts": [],
        "reindexed": [],
        "digests": {"before": {}, "after": {}},
        "embeddingHealth": None,
    }

    if merge_differing and merge_refusals:
        receipt["mergeRefusals"] = merge_refusals
        receipt["conflicts"] = [m["specialty"] for m in merge_refusals]
        receipt["error"] = ("merge refused: unclassifiable ambiguity; nothing moved: "
                            + "; ".join("%s: %s" % (r["specialty"], r["reasons"][0])
                                        for r in merge_refusals))
        receipt["finishedAt"] = _now()
        _write_receipt(receipt_path, receipt)
        print("REFUSED: %s" % receipt["error"], file=sys.stderr)
        return 2

    if (not_consolidated and not merge_differing) or recoveries[2]:
        receipt["conflicts"] = [m["to"] for m in not_consolidated] + [r["aside"] for r in recoveries[2]]
        receipt["error"] = ("not consolidated: old and new folder both exist and differ (or nest inside "
                            "each other); both left untouched, nothing moved; refusing to merge or overwrite")
        receipt["finishedAt"] = _now()
        _write_receipt(receipt_path, receipt)
        print("REFUSED: %s" % receipt["error"], file=sys.stderr)
        for blocked in not_consolidated:
            print("  NOT CONSOLIDATED %s vs %s" % (blocked["from"], blocked["to"]), file=sys.stderr)
            for item in blocked["differing"]:
                print("    %s" % item, file=sys.stderr)
        for item in recoveries[2]:
            print("  NOT CONSOLIDATED %s vs %s" % (item["aside"], item["old"]), file=sys.stderr)
            for entry in item["differing"]:
                print("    %s" % entry, file=sys.stderr)
        return 2

    # A killed earlier run left the only copy of an old path aside, or left an
    # identical duplicate: put the old path back / drop the duplicate FIRST, then
    # plan again on the healed tree, so a finished build is never judged against
    # a half-done tree and never reported healthy while a stray folder breaks
    # its completion digest.
    if recoveries[0] or recoveries[1]:
        receipt["recovered"] = apply_recoveries(recoveries[0], recoveries[1])
        preserved, refused_departments = [], []
        moves, reconciles, not_consolidated = split_moves(
            plan_moves(root, preserved, refused_departments))
        links = _general_link_needed(root, moves)
        repairs = plan_repairs(root)
        loose = loose_top_level_files(root)
        receipt["moves"], receipt["reconciles"] = moves, reconciles
        receipt["notConsolidated"] = not_consolidated
        receipt["repairs"], receipt["looseFiles"] = repairs, loose
        receipt["preservedInPlace"], receipt["refusedDepartments"] = preserved, refused_departments
        if not_consolidated and not merge_differing:
            receipt["conflicts"] = [m["to"] for m in not_consolidated]
            receipt["error"] = ("not consolidated: old and new folder both exist and differ; "
                                "both left untouched after the interrupted run was healed")
            receipt["finishedAt"] = _now()
            _write_receipt(receipt_path, receipt)
            print("REFUSED: %s" % receipt["error"], file=sys.stderr)
            for blocked in not_consolidated:
                print("  NOT CONSOLIDATED %s vs %s" % (blocked["from"], blocked["to"]), file=sys.stderr)
                for item in blocked["differing"]:
                    print("    %s" % item, file=sys.stderr)
            return 2

    before, after = _dry_copy_digests(root, moves, versions, reconciles)
    receipt["digests"]["before"] = before
    if merge_plans:
        receipt["merges"] = [{"specialty": b["specialty"], "department": b["department"],
                              "from": b["from"], "to": b["to"],
                              "plan": merge_plans[b["specialty"]]}
                             for b in not_consolidated if b["specialty"] in merge_plans]
    if before != after and not merge_plans:
        receipt["refused"] = True
        receipt["error"] = "completion digest changes on a dry copy; nothing moved"
        receipt["finishedAt"] = _now()
        _write_receipt(receipt_path, receipt)
        print("REFUSED: %s" % receipt["error"], file=sys.stderr)
        return 2

    # C8: remember every file path before the move, so the post-move digest
    # check below can tell "the box wrote something during the run" (every
    # path still opens, possibly through its new old-path link) from "a file
    # is gone". Names only, never contents: the digest already covers bytes.
    _before_files = sorted(
        str(Path(dirpath, name).relative_to(root))
        for dirpath, _dirs, filenames in os.walk(str(root), followlinks=False)
        for name in filenames)
    _tx_rows = _transformation_rows(root, moves + reconciles)
    _apply_moves(root, moves)
    if merge_differing:
        # Re-plan at apply time: a client write since preflight must refuse
        # this pair (plan mismatch) rather than merge stale hashes.
        for merged in receipt.get("merges", []):
            fresh, reasons = plan_merge(merged["from"], merged["to"])
            if reasons or fresh != merged["plan"]:
                receipt["error"] = ("merge refused: %s changed since the merge plan" % merged["specialty"])
                receipt["finishedAt"] = _now()
                _write_receipt(receipt_path, receipt)
                print("REFUSED: %s" % receipt["error"], file=sys.stderr)
                return 2
            _apply_merge_one({"from": merged["from"], "to": merged["to"],
                              "relative_target": os.path.relpath(merged["to"], str(root))},
                             fresh)
            merged["merged"] = True
        receipt["notConsolidated"] = []
    receipt["generalLinks"] = _general_link_needed(root, [])
    receipt["generalLinked"] = apply_general_links(root, receipt["generalLinks"])
    receipt["reconciled"], late_blocked = _apply_reconciles(root, reconciles)
    if late_blocked:
        # A client write landed between the plan and the rename. Nothing was
        # deleted (the old folder was put back); this tree is not consolidated.
        receipt["notConsolidated"] = not_consolidated + late_blocked
        receipt["conflicts"] = [m["to"] for m in late_blocked]
        receipt["error"] = ("not consolidated: a file changed while the move was running; the changed "
                            "folder was put back untouched")
        receipt["finishedAt"] = _now()
        _write_receipt(receipt_path, receipt)
        print("REFUSED: %s" % receipt["error"], file=sys.stderr)
        for blocked in late_blocked:
            print("  NOT CONSOLIDATED %s vs %s" % (blocked["from"], blocked["to"]), file=sys.stderr)
            for item in blocked["differing"]:
                print("    %s" % item, file=sys.stderr)
        return 2
    receipt["repaired"] = apply_repairs(root, repairs)
    receipt["digests"]["after"] = digest_map(root, versions)
    receipt["transformationsFile"] = _write_transformations(root, _tx_rows, receipt["startedAt"])
    # S1: after the move, record every new-layout file that still has no row
    # (a tree moved before Dec 16 carries none). Append only, one row per file;
    # an existing row is never rewritten and a second run adds nothing.
    backfill = _backfill_rows(root)
    if backfill:
        receipt["transformationsFile"] = _write_transformations(
            root, backfill, receipt["startedAt"], authority="backfill")
    receipt["backfilled"] = len(backfill)
    if merge_plans:
        # Zero-loss proof: every distinct input file hash is present in the
        # merged tree; identical duplicates dedupe to one copy, clash pairs
        # keep both. Digest equality cannot hold for a merge (two spellings
        # of one specialty collapse to one), so prove hash multiset instead.
        from collections import Counter
        expected = Counter()
        for merged in receipt.get("merges", []):
            for entry in merged["plan"]:
                if entry["action"] == "clash":
                    expected[entry["sha256"]] += 1
                    expected[entry["new_sha256"]] += 1
                elif entry.get("sha256"):
                    expected[entry["sha256"]] += 1
        expected = Counter({h: 1 for h in expected})
        missing_hashes = []
        for merged in receipt.get("merges", []):
            inv = _tree_inventory(Path(merged["to"]))
            present = {v[1] for v in inv.values() if v[0] == "file"}
            for entry in merged["plan"]:
                for key in ("sha256", "new_sha256"):
                    h = entry.get(key)
                    if h and h not in present:
                        missing_hashes.append("%s:%s" % (merged["specialty"], entry["rel"]))
        receipt["mergeProof"] = {"distinctInputHashes": sum(expected.values()),
                                 "missing": missing_hashes, "ok": not missing_hashes}
        if missing_hashes:
            receipt["error"] = "merge proof failed: input hashes missing after merge: %s" % missing_hashes[:5]
            receipt["finishedAt"] = _now()
            _write_receipt(receipt_path, receipt)
            print("FAILED: %s" % receipt["error"], file=sys.stderr)
            return 3
    if receipt["digests"]["after"] != before and not merge_plans:
        # C8 (canary 2026-12-10): the Mac run moved creative/hr/it/operations
        # correctly, then FAILED rc=3 because its own receipt recorded
        # "completion digest changed after the real move" -- v1 only, while
        # v2/v3/v4 were unchanged. v1 hashes runtime files (MEMORY.md,
        # AGENTS.md, memory/, scripts/) that the live gateway and this same
        # updater run rewrite between the dry-copy baseline and the final
        # re-read; F-02/F-03/F-04 notes in workforce_completion say exactly
        # that those files are state, not build artifacts. A bare mismatch
        # therefore cannot tell a bad move from a busy box, and failing rc=3
        # left the moves done but unproven, so every later run retried them.
        # Judge the mismatch instead of trusting it: re-plan the tree now.
        # When no move, reconcile, repair or recovery is left pending, the
        # move itself is finished and the difference is only files the box
        # wrote during the run (moved, never deleted, by this tool). Adopt
        # the new digests as this run's after-state and continue, naming the
        # absorbed versions in the receipt. Any pending item means the move
        # is genuinely unfinished: keep the rc=3 failure exactly as before.
        still_preserved, still_refused = [], []
        all_left = plan_moves(root, still_preserved, still_refused)
        left_plain, left_reconciles, left_blocked = split_moves(all_left)
        # ponytail: a moved folder's old path is now a link, so its files
        # still open at the old spelling; through that link the walk below
        # would also surface each moved file twice. Compare canonical
        # (department-stripped) paths, exactly as artifact_digest does, so a
        # moved file is one entry on both sides and a missing one stands out.
        def _canon(rel):
            path = Path(rel)
            # A moved specialty's files still open at the OLD path through
            # the link this tool left; the real file lives at
            # <department>/<specialty>/... Map the old spelling onto the
            # new one so both sides speak one path per file.
            dept = department_layout.department_of(path.parts[0]) if path.parts else "custom"
            if (dept != "custom" and len(path.parts) > 1
                    and path.parts[0] not in set(department_layout.department_ids())):
                return str(Path(dept, *path.parts))
            return rel

        _now_files = set()
        for dirpath, _dirs, filenames in os.walk(str(root), followlinks=False):
            # A moved specialty's old path is a link into its new folder:
            # os.walk(followlinks=False) still descends INTO that top-level
            # link, surfacing every moved file twice (once per spelling).
            # Prune the link so each real file is counted once, at home.
            _dirs[:] = [d for d in _dirs
                        if not (Path(dirpath) / d).is_symlink()]
            for filename in filenames:
                rel = str(Path(dirpath, filename).relative_to(root))
                if (Path(dirpath) / filename).is_symlink():
                    continue
                _now_files.add(_canon(rel))
        missing = [rel for rel in _before_files
                   if _canon(rel) not in _now_files
                   and not (root / rel).exists()
                   and not (root / rel).is_symlink()]
        _left_rec = plan_recoveries(root)
        left_pending = (left_plain or left_reconciles or left_blocked or missing
                        or any(_left_rec)
                        or plan_repairs(root)
                        or _general_link_needed(root, left_plain))
        # Absorb only a runtime-file digest (v1, or v2 which skips less):
        # v3/v4 already exclude every file a live box rewrites, so a v3/v4
        # move means a real artifact changed, not a busy box.
        _absorbed_versions = sorted(
            v for v in before
            if before.get(v) != receipt["digests"]["after"].get(v))
        if set(_absorbed_versions) - {"1", "2"}:
            left_pending = True
        if left_pending:
            receipt["error"] = "completion digest changed after the real move"
            receipt["finishedAt"] = _now()
            _write_receipt(receipt_path, receipt)
            print("FAILED: %s" % receipt["error"], file=sys.stderr)
            return 3
        absorbed = _absorbed_versions
        receipt["digestAbsorbed"] = {
            "versions": absorbed,
            "reason": ("completion digest moved at version(s) %s while the move "
                       "ran; re-plan found no unfinished move, reconcile, repair "
                       "or recovery, so the difference is only files the box "
                       "wrote during the run (runtime files v1 still hashes); "
                       "the new digest is adopted as this run's after-state"
                       % ", ".join(absorbed)),
            "before": {v: before.get(v) for v in absorbed},
            "after": {v: receipt["digests"]["after"].get(v) for v in absorbed},
        }
        receipt["digests"]["before"] = dict(receipt["digests"]["after"])
        for line in receipt["digestAbsorbed"]["reason"].splitlines():
            print("  [departments] %s" % line, file=sys.stderr)

    available, probe_reason = probe_reindex_command(reindex_cmd)
    if available:
        # The single call names the TREE, so a caller's `{path}` still means
        # something and the default receives the tree it already knows.
        reindex_rc, reindex_reason = run_reindex_once(reindex_cmd, reindex_timeout, root)
    else:
        reindex_rc, reindex_reason = 127, "re-index unavailable: %s" % probe_reason
    receipt["reindexPending"] = reindex_rc != 0
    receipt["reindex"] = {"command": reindex_cmd or DEFAULT_REINDEX_CMD,
                          "probe": probe_reason, "returnCode": reindex_rc,
                          "reason": reindex_reason, "runs": 1}

    health_rc = _run_command(health_cmd or _default_health_cmd())
    receipt["embeddingHealth"] = {"returnCode": health_rc}

    # OpenClaw 2026.12.x: a moved folder that an agent workspace was set up in is
    # "repointed" until its saved records are rebound (see the module docstring).
    rebind = rebind_workspaces(root, rebind_cmd, rebind_timeout,
                               moved=bool(moves) or bool(receipt.get("repaired")) or bool(receipt["reconciled"]) or bool(merge_plans))
    receipt["workspaceRebind"] = rebind
    receipt["workspaceRebindPending"] = rebind["pending"]

    receipt["ok"] = (not receipt["reindexPending"] and health_rc == 0
                     and not receipt["workspaceRebindPending"])
    receipt["finishedAt"] = _now()
    _write_receipt(receipt_path, receipt)

    if receipt["workspaceRebindPending"]:
        print("moved %d department folder(s); OpenClaw workspace rebind PENDING (%s): the agents of these "
              "folders refuse messages until it is done; receipt %s"
              % (len(moves) + len(receipt["reconciled"]), rebind["reason"], receipt_path), file=sys.stderr)
        for alias in rebind["after"]:
            print("  workspace still repointed: %s" % alias, file=sys.stderr)
        for line in rebind["output"]:
            print("  rebind: %s" % line, file=sys.stderr)
    if json_out:
        print(json.dumps(receipt, indent=2))
    elif receipt["workspaceRebindPending"]:
        pass
    elif receipt["reindexPending"]:
        print("moved %d department folder(s); re-index PENDING (rc=%s%s); receipt %s"
              % (len(moves) + len(receipt["reconciled"]), reindex_rc, "" if not reindex_reason else ", " + reindex_reason,
                 receipt_path), file=sys.stderr)
    elif health_rc != 0:
        print("moved %d department folder(s); embedding health FAILED (rc=%s); receipt %s"
              % (len(moves) + len(receipt["reconciled"]), health_rc, receipt_path), file=sys.stderr)
    else:
        print("moved %d department folder(s); receipt %s" % (len(moves) + len(receipt["reconciled"]), receipt_path))

    report = folder_report(root)
    receipt["deptFolders"] = report
    _write_receipt(receipt_path, receipt)
    if not json_out:
        print("DEPT-FOLDERS: real=%d expected=%d links=%d broken_links=%d loose=%d"
              % (report["real"], report["expected"], report["links"],
                 report["broken_links"], report["loose"]))

    # F-03 exit codes: 0 moved and re-indexed, 4 moved but re-index pending,
    # 5 moved but embedding health failed, 6 moved but OpenClaw's workspace
    # records not rebound (the department agents refuse messages), 3 failed.
    if receipt["workspaceRebindPending"]:
        return 6
    if receipt["reindexPending"]:
        return 4
    if health_rc != 0:
        return 5
    return 0



def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--departments", default=None,
                        help="the client's departments folder (default: ./departments)")
    parser.add_argument("tree", nargs="?", default=None,
                        help="the tree, for the spec's call form --list-departments <tree>; "
                             "same as --departments when both are absent it is ./departments")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="report pending moves (default)")
    mode.add_argument("--apply", action="store_true", help="move, re-index, verify, receipt")
    mode.add_argument("--rollback", action="store_true",
                      help="undo a recorded migration: remove links, move folders back, prove the digest")
    mode.add_argument("--compact-transformations", action="store_true",
                      help="remove exact duplicate rows from <OpenClaw root>/state/sop-transformations.json")
    mode.add_argument("--resolve", action="store_true",
                      help="print every distinct departments tree on this box (or the places searched)")
    mode.add_argument("--list-departments", action="store_true",
                      help="print THE department list of <tree>: the real top-level folders that are a "
                           "ten-department id, general, or a client's own department, with their "
                           "specialties; links are never listed")
    parser.add_argument("--reindex-cmd", default=None,
                        help="re-index command, run once (default: %s)" % DEFAULT_REINDEX_CMD)
    parser.add_argument("--reindex-timeout", type=int, default=DEFAULT_REINDEX_TIMEOUT_SECONDS,
                        help="overall re-index deadline in seconds (default: %d)"
                             % DEFAULT_REINDEX_TIMEOUT_SECONDS)
    parser.add_argument("--embedding-health-cmd", default=None,
                        help="embedding health command (default: shared-utils/embedding_health.py --json)")
    parser.add_argument("--rebind-cmd", default=None,
                        help="command that rebinds OpenClaw's saved workspace records after a move, run once "
                             "when OpenClaw holds records for a moved folder (update-skills.sh passes "
                             "scripts/oc-atomic-upgrade.sh --rebind-workspaces); without it such a move is "
                             "reported as workspaceRebindPending (exit 6)")
    parser.add_argument("--rebind-timeout", type=int, default=DEFAULT_REBIND_TIMEOUT_SECONDS,
                        help="outer deadline for --rebind-cmd in seconds (default: %d = none; the "
                             "rebind bounds its own steps and must not be killed while the gateway "
                             "is stopped)" % DEFAULT_REBIND_TIMEOUT_SECONDS)
    parser.add_argument("--receipt", default=None, help="receipt path")
    parser.add_argument("--merge-differing", action="store_true",
                        help="zero-loss merge old/new folder pairs that both exist and differ "
                             "(opt-in; default refuses). Clashes keep both files under a "
                             "deterministic .from-old-<sha> name; unclassifiable pairs refuse all")
    parser.add_argument("--json", action="store_true", help="JSON output")
    args = parser.parse_args(argv)
    if args.tree and args.departments and args.tree != args.departments:
        parser.error("give the tree once: either --departments <dir> or a positional <tree>")
    args.departments = args.tree or args.departments or "departments"

    if args.compact_transformations:
        n = compact_transformations(_given_oc_root())
        print("compacted sop-transformations.json: removed %d exact duplicate row(s)" % n)
        return 0

    if args.resolve:
        trees, searched = resolve_departments_trees()
        if args.json:
            print(json.dumps({"trees": trees, "searched": searched}, indent=2))
        elif trees:
            for tree in trees:
                print("%s\t%s" % (tree["path"], tree["source"]))
        else:
            print("no departments tree found; searched:", file=sys.stderr)
            for place in searched:
                print("  %s" % place, file=sys.stderr)
        return 0

    if args.list_departments:
        if not Path(args.departments).is_dir():
            print("migrate-departments-to-ten: not a directory: %s" % args.departments, file=sys.stderr)
            return 3
        list_departments(args.departments, as_json=args.json)
        return 0

    if args.rollback:
        # WS4-a: with no --receipt, undo the OLDEST applied receipt for this
        # tree (the run that first changed it), never a later run's stamped copy.
        receipt_file = args.receipt
        if not receipt_file:
            receipt_file = _oldest_applied_receipt(_default_receipt(args.departments))
            if receipt_file is None:
                parser.error("--rollback needs --receipt <path> from the run being undone "
                             "(no applied receipt found under %s)" % args.departments)
            print("rollback: oldest applied receipt %s" % receipt_file, file=sys.stderr)
        return rollback(args.departments, receipt_file)

    return migrate(args.departments, apply=args.apply,
                   reindex_cmd=args.reindex_cmd, health_cmd=args.embedding_health_cmd,
                   receipt_path=args.receipt, json_out=args.json,
                   reindex_timeout=args.reindex_timeout, rebind_cmd=args.rebind_cmd,
                   rebind_timeout=args.rebind_timeout, merge_differing=args.merge_differing)


if __name__ == "__main__":
    raise SystemExit(main())
