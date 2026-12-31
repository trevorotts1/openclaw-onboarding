#!/usr/bin/env python3
"""
cc_paths.py — ONE resolver for "where is the Command Center, and which database
does it actually open".

WS16 (dec8 CC-SETUP), frozen contract in SPEC-DEC8-ALL-FIXES Part 3.0:

    cc_dir()      the dir= line of <root>/skills/.command-center-state first,
                  then the existing candidates.
    cc_db_path()  the database the Command Center ITSELF would open: its
                  DATABASE_PATH from its own .env.local, else its default.
                  A database whose highest migration id is lower than the
                  checkout's is REFUSED (never silently opened).
    --json        {cc_dir, cc_db_path, cc_head, db_max_migration,
                   checkout_max_migration, stale_candidates}

It MOVES and DELETES nothing, ever. Read-only by construction: sqlite3 is opened
with mode=ro and the only file reads are .command-center-state, .env.local,
migrations.ts and cc-compat.json.

Why this exists: the shipped checks looked in fixed folders
(~/projects/command-center, /data/projects/command-center) and never read the
state file the installer itself writes, so on the operator Mac the embeddings
health check PASSED while reading a database last written October 22. See
SPEC Part 2 rows 7 and 24. Every tool that opens the CC database must import
this module instead of keeping its own candidate list.

Add to the pin check:
    python3 cc_paths.py --check-pin [--cc-checkout PATH]
prints which dec8 units (WS5 WS6 WS11 WS15 WS18 WS16) have NO merge commit in
the range of the tag pinned in Onboarding cc-compat.json. Read-only; it never
edits the pin.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import subprocess
import sys
from pathlib import Path

DEC8_UNITS = ("WS5", "WS6", "WS11", "WS15", "WS18", "WS16")

# Layout candidates, in order, used only when the state file names no usable
# dir. These are the two shipped install roots (embedding_health.py:1577-1578);
# the Mac's live checkout (~/projects/mission-control) is reached through the
# state file, not by guessing.
CC_DIR_CANDIDATES = (
    lambda: Path("/data/projects/command-center"),
    lambda: Path.home() / "projects" / "command-center",
)

# Which existing mission-control.db files count as "stale candidates" in the
# report. resolve_db.py knows the same layouts; this list is deliberately a
# superset of the Mac shapes named in SPEC Part 2 row 24.
DB_CANDIDATES = (
    lambda: Path.home() / "data" / "mission-control.db",
    lambda: Path.home() / "projects" / "command-center" / "mission-control.db",
    lambda: Path.home() / "projects" / "mission-control" / "mission-control.db",
    lambda: Path("/data/projects/command-center/mission-control.db"),
)


def openclaw_root(root: Path | None = None) -> Path:
    if root is not None:
        return Path(root)
    env = os.environ.get("OPENCLAW_ROOT", "").strip()
    if env:
        return Path(env).expanduser()
    for cand in (Path("/data/.openclaw"), Path.home() / ".openclaw"):
        if cand.is_dir():
            return cand
    return Path.home() / ".openclaw"


def _read_state(root: Path) -> dict:
    """Parse <root>/skills/.command-center-state (key=value per line)."""
    state = root / "skills" / ".command-center-state"
    out: dict[str, str] = {}
    try:
        for line in state.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip()
    except OSError:
        pass
    return out


def cc_dir(root: Path | None = None) -> Path | None:
    """The Command Center checkout: state-file dir= first, then the candidates."""
    root = openclaw_root(root)
    stated = _read_state(root).get("dir", "")
    if stated:
        cand = Path(os.path.expanduser(stated))
        if cand.is_dir():
            return cand
    for cand in CC_DIR_CANDIDATES:
        p = cand()
        if p.is_dir():
            return p
    return None


def _env_local_db(cc: Path) -> Path | None:
    """DATABASE_PATH from <cc>/.env.local, home-expanded, relative => under cc."""
    try:
        text = (cc / ".env.local").read_text(encoding="utf-8")
    except OSError:
        return None
    value = ""
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("export "):
            line = line[7:].lstrip()
        if line.startswith("DATABASE_PATH="):
            value = line.split("=", 1)[1].strip().strip("'\"")
    if not value:
        return None
    p = Path(os.path.expanduser(value))
    return p if p.is_absolute() else cc / p


def _default_db(cc: Path) -> Path | None:
    """The database the CC server opens with no DATABASE_PATH set.

    The server resolves DB_PATH = DATABASE_PATH || <cwd>/mission-control.db
    (src/lib/db/index.ts), and the shipped ecosystem config points cwd's data
    folder at INSTALL_DIR/../data (resolve_db.py documents the same Mac fact).
    The checkout's own mission-control.db is preferred: an abandoned copy under
    <cc.parent>/data can shadow it (148 behind a 198 checkout on 2026-12-31),
    so a candidate behind the checkout's migrations is skipped while a current
    one exists.
    """
    present = [c for c in (
        cc / "mission-control.db",
        cc.parent / "data" / "mission-control.db",
        cc / "data" / "mission-control.db",
        cc / "db" / "mission-control.db",
    ) if c.is_file()]
    if not present:
        return None
    checkout_max = _checkout_max_migration(cc)
    if checkout_max is not None:
        for cand in present:
            db_max = _db_max_migration(cand)
            if db_max is not None and db_max >= checkout_max:
                return cand
    return present[0]


def _db_companies(db: Path) -> list[str] | None:
    """All company slugs the database serves, or None when unreadable/absent.

    Read-only. None (undetermined) only for a genuinely unreadable DB;
    an empty list is a readable DB serving no company.
    """
    try:
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=5)
        try:
            has = con.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='companies'"
            ).fetchone()
            slugs = [str(r[0]) for r in con.execute("SELECT slug FROM companies")] if has else []
        finally:
            con.close()
    except sqlite3.Error:
        return None
    return slugs


def _db_company(db: Path) -> str | None:
    slugs = _db_companies(db)
    return slugs[0] if slugs is not None and len(slugs) == 1 else None


def _cc_workspace(cc: Path | None) -> str | None:
    """CC_WORKSPACE from env then the checkout's .env.local (real source, Z22 D3)."""
    v = os.environ.get("CC_WORKSPACE", "").strip()
    if v:
        return v
    if cc is not None:
        try:
            for line in (cc / ".env.local").read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if line.startswith("export "):
                    line = line[7:].lstrip()
                if line.startswith("CC_WORKSPACE="):
                    value = line.split("=", 1)[1].strip().strip("'\"")
                    if value:
                        return value
        except OSError:
            pass
    return None


def _db_max_migration(db: Path) -> int | None:
    """Highest id in the DB's own _migrations ledger, or None when unreadable."""
    try:
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=5)
        try:
            exists = con.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='_migrations'"
            ).fetchone()
            if not exists:
                return 0
            ids = [r[0] for r in con.execute("SELECT id FROM _migrations").fetchall()]
        finally:
            con.close()
    except sqlite3.Error:
        return None
    nums = []
    for i in ids:
        m = re.match(r"^0*(\d+)$", str(i))
        if m:
            nums.append(int(m.group(1)))
    return max(nums) if nums else 0


def _checkout_max_migration(cc: Path | None) -> int | None:
    """Highest migration id in the checkout's migrations.ts, or None."""
    if cc is None:
        return None
    try:
        text = (cc / "src" / "lib" / "db" / "migrations.ts").read_text(encoding="utf-8")
    except OSError:
        return None
    nums = [int(m) for m in re.findall(r"id:\s*'(\d+)'", text)]
    return max(nums) if nums else None


def _existing_db_candidates(cc: Path | None) -> list[Path]:
    """Every read-only candidate path that exists, de-duplicated, stable order."""
    seen: list[Path] = []
    keys: set[str] = set()

    def add(p: Path | None) -> None:
        if p is None:
            return
        try:
            key = str(p.resolve())
        except OSError:
            key = str(p)
        if key in keys:
            return
        keys.add(key)
        seen.append(p)

    env_db = os.environ.get("DATABASE_PATH", "").strip()
    if env_db:
        add(Path(os.path.expanduser(env_db)))
    if cc is not None:
        add(_env_local_db(cc))
    for cand in DB_CANDIDATES:
        add(cand())
    return [p for p in seen if p.is_file()]


def resolve(root: Path | None = None, cc: Path | None = None) -> dict:
    """The frozen --json payload. Never writes, never deletes."""
    root = openclaw_root(root)
    state = _read_state(root)
    cc = Path(cc) if cc is not None else cc_dir(root)
    checkout_max = _checkout_max_migration(cc)

    db: Path | None = None
    if cc is not None:
        env_db = os.environ.get("DATABASE_PATH", "").strip()
        if env_db:
            cand = Path(os.path.expanduser(env_db))
            db = cand if cand.is_file() else None
        if db is None:
            cand = _env_local_db(cc)
            db = cand if cand is not None and cand.is_file() else None
        if db is None:
            db = _default_db(cc)

    db_max = _db_max_migration(db) if db is not None else None
    refused = False
    reason = None
    if db is not None and checkout_max is not None and db_max is not None and db_max < checkout_max:
        refused = True
        reason = (
            f"stale database: {db} is at migration {db_max}, "
            f"the checkout is at {checkout_max}"
        )

    selected = None if refused else db
    stale = [str(p) for p in _existing_db_candidates(cc) if selected is None or p.resolve() != selected.resolve()]

    head = state.get("head", "") or None
    if head is None and cc is not None:
        try:
            head = subprocess.run(
                ["git", "-C", str(cc), "rev-parse", "HEAD"],
                capture_output=True, text=True, timeout=10, check=False,
            ).stdout.strip() or None
        except (OSError, subprocess.SubprocessError):
            head = None

    return {
        "cc_dir": str(cc) if cc is not None else None,
        "cc_db_path": str(selected) if selected is not None else None,
        "cc_head": head,
        "db_max_migration": db_max,
        "checkout_max_migration": checkout_max,
        "stale_candidates": stale,
        "refused": refused,
        "refusal_reason": reason,
    }


def _build_state(root: Path) -> dict:
    """<root>/workspace/.workforce-build-state.json ({} when absent/unreadable)."""
    try:
        data = json.loads(
            (root / "workspace" / ".workforce-build-state.json").read_text(encoding="utf-8")
        )
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _selected_company(root: Path, cc: Path | None) -> str | None:
    """The company this box says it serves: CC COMPANY_SLUG, else build-state slug."""
    if cc is not None:
        try:
            for line in (cc / ".env.local").read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if line.startswith("export "):
                    line = line[7:].lstrip()
                if line.startswith("COMPANY_SLUG="):
                    value = line.split("=", 1)[1].strip().strip("'\"")
                    if value:
                        return value
        except OSError:
            pass
    state = _build_state(root)
    for key in ("companySlug", "clientSlug"):
        value = state.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def deployment(root: Path | None = None, cc: Path | None = None) -> dict:
    """The trusted deployment tuple and ONE status every consumer publishes.

    Owner: Z22 (service, database and installation identity used by 08, 09 and
    Skill 75). Read-only: opens nothing but .command-center-state, .env.local,
    build-state, migrations.ts and the database in mode=ro, so a missing
    database is never created as an empty file.

    status is exactly one of:
      current           the checkout the state file names is the one resolved,
                        its database is that checkout's own, not stale, and the
                        company it serves matches the box's selected company
      stale-db          the database is behind the checkout's migrations
      wrong-company     the database serves a company the box did not select
      service-missing   a state file NAMES a checkout/dir that is gone: the
                        service is EXPECTED here and is missing (blocks)
      ambiguous         several distinct live databases claim the same box
      not-installed     intentionally absent: no state file, no checkout (the
                        headless/never-had-a-dashboard case; never a failure)
      interview-pending onboarding is incomplete: unproven, nothing retired
    """
    root = openclaw_root(root)
    state = _read_state(root)
    stated = state.get("dir", "").strip()
    resolved = resolve(root, cc)
    cc_path = Path(resolved["cc_dir"]) if resolved["cc_dir"] else None
    build = _build_state(root)

    if state.get("state") == "absent" and not stated:
        # Z22 D1: updater's own no-dashboard marker is authoritative absence.
        status, why = "not-installed", "state=absent marker: intentionally absent Command Center"
        return {
            "status": status, "reason": why,
            "client": _selected_company(root, None),
            "installation": None, "workspace": _cc_workspace(None),
            "database": None, "revision": resolved["cc_head"],
            "db_max_migration": resolved["db_max_migration"],
            "checkout_max_migration": resolved["checkout_max_migration"],
            "stale_candidates": resolved["stale_candidates"],
        }
    if stated and (cc_path is None or not Path(os.path.expanduser(stated)).is_dir()):
        status, why = "service-missing", (
            "skills/.command-center-state names %s but no such checkout exists" % stated
        )
        return {
            "status": status, "reason": why,
            "client": _selected_company(root, None),
            "installation": None, "workspace": _cc_workspace(None),
            "database": None, "revision": resolved["cc_head"],
            "db_max_migration": resolved["db_max_migration"],
            "checkout_max_migration": resolved["checkout_max_migration"],
            "stale_candidates": resolved["stale_candidates"],
        }
    elif cc_path is None:
        # A box that never had a dashboard: its own outcome, checked BEFORE the
        # interview so an absent board is never mislabelled as an unfinished one.
        status, why = "not-installed", "no Command Center state file or checkout on this box"
    elif build.get("interviewComplete") is not True:
        status, why = "interview-pending", "interviewComplete is not true; deployment unproven"
    elif resolved["refused"]:
        status, why = "stale-db", resolved["refusal_reason"] or "stale database"
    else:
        db = Path(resolved["cc_db_path"]) if resolved["cc_db_path"] else None
        wanted = _selected_company(root, cc_path)
        served_all = _db_companies(db) if db is not None else None
        if db is None:
            status, why = "service-missing", "checkout %s has no readable database" % cc_path
        elif wanted and served_all is not None and wanted not in served_all:
            status, why = "wrong-company", (
                "database serves %r, the box selected %r" % (served_all, wanted)
            )
        elif not stated:
            # No state file: the checkout came from candidate order, so a second
            # live database at a different level means no authoritative selector.
            levels = {resolved["db_max_migration"]}
            for cand in resolved["stale_candidates"]:
                levels.add(_db_max_migration(Path(cand)))
            if len(levels) > 1:
                status, why = "ambiguous", (
                    "no .command-center-state and %d live databases at different "
                    "migration levels; none can be proven the one the service opens"
                    % (len(levels) + 1)
                )
            else:
                status, why = "current", "resolved by candidate order; no state file"
        else:
            status, why = "current", ""

    return {
        "status": status,
        "reason": why,
        "client": _selected_company(root, cc_path),
        "installation": str(cc_path) if cc_path is not None else None,
        "workspace": _cc_workspace(cc_path),
        "database": None if status == "service-missing" else resolved["cc_db_path"],
        "revision": resolved["cc_head"],
        "db_max_migration": resolved["db_max_migration"],
        "checkout_max_migration": resolved["checkout_max_migration"],
        "stale_candidates": resolved["stale_candidates"],
    }


def _load_compat(repo_root: Path) -> dict:
    return json.loads((repo_root / "cc-compat.json").read_text(encoding="utf-8"))


def check_pin(cc_checkout: Path | None = None, repo_root: Path | None = None) -> list[str]:
    """Units whose dec8 merge commit is NOT in the pinned tag's range.

    Read-only: `git log` against the pinned tag. A unit counts as present when a
    merge commit subject names its branch (dec8/WS<n>) or its PR title tag.
    Returns the MISSING unit ids (empty list == all present).
    """
    repo_root = repo_root or Path(__file__).resolve().parent.parent
    compat = _load_compat(repo_root)
    tag = str(compat.get("commandCenter", {}).get("pinnedTag") or "").strip()
    if not tag:
        raise SystemExit("cc-compat.json has no commandCenter.pinnedTag")
    cc = Path(cc_checkout) if cc_checkout else cc_dir()
    if cc is None:
        raise SystemExit("no Command Center checkout to read")
    proc = subprocess.run(
        ["git", "-C", str(cc), "log", "--merges", "--format=%s", tag, "--"],
        capture_output=True, text=True, timeout=120, check=False,
    )
    if proc.returncode != 0:
        raise SystemExit(f"git log {tag} failed: {proc.stderr.strip()}")
    subjects = proc.stdout
    missing = []
    for unit in DEC8_UNITS:
        needle = f"dec8/{unit}"
        alt = f"[{unit}]"
        if needle not in subjects and alt not in subjects:
            missing.append(unit)
    print(f"pin={tag} checkout={cc}")
    print("missing: " + (", ".join(missing) if missing else "(none)"))
    return missing


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Resolve the Command Center dir and database (read-only).")
    ap.add_argument("--json", action="store_true", help="print the frozen JSON payload")
    ap.add_argument("--root", help="OpenClaw root (default: $OPENCLAW_ROOT, /data/.openclaw, ~/.openclaw)")
    ap.add_argument("--cc-dir", help="Command Center checkout (default: resolve it)")
    ap.add_argument("--check-pin", action="store_true", help="read-only: which dec8 units the pinned tag lacks")
    ap.add_argument("--cc-checkout", help="checkout used by --check-pin")
    ap.add_argument("--deployment", action="store_true",
                    help="print the Z22 deployment identity tuple and its one status")
    args = ap.parse_args(argv)

    if args.check_pin:
        missing = check_pin(
            Path(args.cc_checkout) if args.cc_checkout else (Path(args.cc_dir) if args.cc_dir else None)
        )
        return 0 if not missing else 1

    if args.deployment:
        payload = deployment(
            Path(args.root) if args.root else None,
            Path(args.cc_dir) if args.cc_dir else None,
        )
        if args.json:
            print(json.dumps(payload, indent=2))
        else:
            print(payload["status"])
        return 0 if payload["status"] in ("current", "not-installed") else 1

    payload = resolve(
        Path(args.root) if args.root else None,
        Path(args.cc_dir) if args.cc_dir else None,
    )
    if args.json:
        print(json.dumps(payload, indent=2))
    else:
        print(payload["cc_db_path"] or "(no database resolved)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
