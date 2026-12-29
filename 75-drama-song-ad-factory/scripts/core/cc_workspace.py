#!/usr/bin/env python3
"""cc_workspace — the box's own Command Center workspace for Skill 75 (dec8 G12).

F11 parks a stage card on the Command Center for every approval ask, but the
card path was skipped whenever `CC_WORKSPACE` was empty, and on the operator Mac
that variable is not set. This module answers ONE question, read-only:

    which workspace id does this box's Command Center carry for Skill 75?

Skill 75's owning department is `video` (department-wiring/drama-song-ad-factory.md,
`skill-department-map.json` skill 75 -> departments ["video"]), so the row is
looked up by slug, then id, then name.

It writes NOTHING: not an env file, not a settings file, not the database (the
database is opened read-only). When there is no Command Center, or its workspace
table cannot be read, it returns "" and the caller behaves exactly as it did
before G12 — chat only, no card, no error.

The Command Center lookup copies the frozen rule from SPEC-DEC8-ALL-FIXES Part 3.0
(`shared-utils/cc_paths.py`, WS16): the `dir=` line of
`<root>/skills/.command-center-state` first, then the shipped candidates, then
the database that Command Center itself would open (its own `.env.local`
DATABASE_PATH, else its default). SPEC 3.0 says a workstream that needs the path
before WS16 merges copies the rule locally and says so in its ticket.
"""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path

#: Skill 75's owning department (skill-department-map.json skill "75").
DEPARTMENT = "video"


def openclaw_root(root=None):
    if root is not None:
        return Path(root)
    env = (os.environ.get("OPENCLAW_ROOT") or "").strip()
    if env:
        return Path(os.path.expanduser(env))
    for cand in (Path("/data/.openclaw"), Path.home() / ".openclaw"):
        if cand.is_dir():
            return cand
    return Path.home() / ".openclaw"


def _state(root):
    out = {}
    try:
        for line in (root / "skills" / ".command-center-state").read_text(
                encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip()
    except OSError:
        pass
    return out


def cc_dir(root=None):
    root = openclaw_root(root)
    state = _state(root)
    stated = state.get("dir", "")
    if stated:
        # Z22: the state file is the box's authoritative statement. When it names
        # a checkout that is gone, the service is EXPECTED there and missing --
        # returning a legacy candidate would silently read a different copy.
        cand = Path(os.path.expanduser(stated))
        return cand if cand.is_dir() else None
    if state:
        return None  # a state file with no dir= proves nothing; never guess
    for cand in (Path("/data/projects/command-center"),
                 Path.home() / "projects" / "command-center"):
        if cand.is_dir():
            return cand
    return None


def cc_db(cc):
    """The database Command Center itself would open, read-only."""
    stated = ""
    try:
        for line in (cc / ".env.local").read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line.startswith("export "):
                line = line[7:].lstrip()
            if line.startswith("DATABASE_PATH="):
                value = line.split("=", 1)[1].strip().strip("'\"")
                if value:
                    stated = value
    except OSError:
        pass
    if stated:
        # Z22.3: an explicit DATABASE_PATH that is not there is an UNDETERMINED
        # database, never a reason to open some other, legacy copy.
        p = Path(os.path.expanduser(stated))
        p = p if p.is_absolute() else cc / p
        return p if p.is_file() else None
    for cand in (cc.parent / "data" / "mission-control.db",
                 cc / "mission-control.db",
                 cc / "data" / "mission-control.db"):
        if cand.is_file():
            return cand
    return None


def active_company(con):
    """The box's own company id, or "" when the box does not name exactly one.

    Z08 (B1/B2): a database can carry two companies (and archived workspaces).
    Skill 75's workspace must resolve INSIDE this box's company, never by slug
    alone — two companies can both carry a `video` team, and the archived one
    is not a target.

    The configured identity wins (MC_COMPANY_ID, then OPENCLAW_COMPANY_ID —
    the same variables Command Center reads). Absent both, the box resolves
    only when ONE company owns live workspaces; two or more is a HOLD ("")
    rather than a guess, because a wrong-team card is not repairable.
    """
    for value in ((os.environ.get("MC_COMPANY_ID") or "").strip(),
                  (os.environ.get("OPENCLAW_COMPANY_ID") or "").strip()):
        if value:
            return value
    try:
        rows = con.execute(
            "SELECT DISTINCT COALESCE(company_id,'') FROM workspaces "
            "WHERE archived_at IS NULL").fetchall()
    except sqlite3.Error:
        return ""
    companies = [str(r[0] or "") for r in rows if (r[0] or "")]
    return companies[0] if len(companies) == 1 else ""


def workspace(root=None):
    """The box's Skill 75 workspace id/slug, or "" (no board, unreadable, absent)."""
    try:
        cc = cc_dir(root)
        if cc is None:
            return ""
        db = cc_db(cc)
        if db is None:
            return ""
        con = sqlite3.connect("file:%s?mode=ro" % db, uri=True, timeout=5)
        try:
            company = active_company(con)
            cols = {r[1] for r in con.execute("PRAGMA table_info(workspaces)").fetchall()}
            if "company_id" in cols and "archived_at" in cols:
                if not company:
                    return ""  # nothing provable -> hold, never a foreign team's row
                # Company-scoped and archived-excluded, matching Command Center's
                # own workspace rule. Several live matches is ambiguous -> "".
                rows = con.execute(
                    "SELECT id FROM workspaces WHERE company_id=? AND archived_at IS NULL "
                    "AND (lower(slug)=? OR lower(id)=? OR lower(name)=?)",
                    (company, DEPARTMENT, DEPARTMENT, DEPARTMENT)).fetchall()
            elif "company_id" in cols or "archived_at" in cols:
                return ""  # half-migrated board: whose row, or whether it is live, is unknown -> hold
            else:
                # Pre-company schema (a box older than migration 012): keep the
                # exact pre-Z08 lookup, since there is no second company to confuse.
                rows = con.execute(
                    "SELECT id FROM workspaces WHERE lower(slug)=? OR lower(id)=? OR lower(name)=?",
                    (DEPARTMENT, DEPARTMENT, DEPARTMENT)).fetchall()
            row = rows[0] if len(rows) == 1 else None
        finally:
            con.close()
        return str(row[0] or "") if row else ""
    except (OSError, sqlite3.Error, ValueError):
        return ""


def resolve(env=None):
    """The workspace the card path should bind: the env value first, else the box's own.

    `env` is the process environment (injectable for tests).
    """
    env = os.environ if env is None else env
    value = (env.get("CC_WORKSPACE") or "").strip()
    return value or workspace()
