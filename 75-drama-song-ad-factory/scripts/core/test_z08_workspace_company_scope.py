#!/usr/bin/env python3
"""Z08 — Skill 75's workspace binds to the ACTIVE company, never a foreign team.

`cc_workspace.workspace()` used to look the workspace up by slug alone with
`LIMIT 1`. A Command Center database can carry two companies (and archived
workspaces), so a second company's `video` team — or this company's ARCHIVED
one — could answer and file Skill 75's approval card against the wrong team.

The scoped rule this pins:
  a. the configured identity (MC_COMPANY_ID, then OPENCLAW_COMPANY_ID) wins;
  b. with no identity, the box resolves only when ONE company owns live
     workspaces; two companies is a HOLD, never a pick;
  c. archived rows are never the target;
  d. a pre-company schema (older than migration 012) keeps its exact old lookup,
     since there is no second company to confuse;
  e. a hand-set CC_WORKSPACE still wins and the database is never consulted;
  f. a board with only one of company_id / archived_at is a HOLD.

Run: python3 test_z08_workspace_company_scope.py   (pytest-collectable)
"""
from __future__ import annotations
# --- s75 test isolation: the one shared entry (tests/s75_isolation.py) ---
import importlib.util as _s75u, os as _s75o
_s75p = _s75o.path.abspath(__file__)
while _s75p != _s75o.path.dirname(_s75p) and not _s75o.path.isfile(_s75o.path.join(_s75p, "tests", "s75_isolation.py")):
    _s75p = _s75o.path.dirname(_s75p)
_s75f = _s75o.path.join(_s75p, "tests", "s75_isolation.py")
if _s75o.path.isfile(_s75f):
    _s75s = _s75u.spec_from_file_location("s75_isolation_entry", _s75f)
    _s75m = _s75u.module_from_spec(_s75s)
    _s75s.loader.exec_module(_s75m)
    _s75m.ensure_armed()
del _s75u, _s75o
# --- end s75 test isolation ---

import os
import shutil
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

CORE = Path(__file__).resolve().parent
sys.path.insert(0, str(CORE))

import cc_workspace  # noqa: E402

ENV_KEYS = ("CC_WORKSPACE", "MC_COMPANY_ID", "OPENCLAW_COMPANY_ID", "OPENCLAW_ROOT")


def _board(rows, with_company=True):
    """A stand-in Command Center: its own .env.local DATABASE_PATH + workspaces."""
    home = tempfile.mkdtemp(prefix="z08-ws-")
    cc = Path(home) / "cc"
    cc.mkdir(parents=True)
    data = Path(home) / "ccdata"
    data.mkdir()
    db = data / "mission-control.db"
    con = sqlite3.connect(db)
    if with_company:
        con.execute(
            "CREATE TABLE workspaces (id TEXT PRIMARY KEY, slug TEXT, name TEXT, "
            "company_id TEXT, archived_at TEXT)")
    else:
        con.execute("CREATE TABLE workspaces (id TEXT PRIMARY KEY, slug TEXT, name TEXT)")
    con.executemany(
        "INSERT INTO workspaces VALUES (%s)" % ",".join("?" * len(rows[0])), rows)
    con.commit()
    con.close()
    (cc / ".env.local").write_text("DATABASE_PATH=%s\n" % db, encoding="utf-8")
    root = Path(home) / ".openclaw"
    (root / "skills").mkdir(parents=True)
    (root / "skills" / ".command-center-state").write_text(
        "state=current\ndir=%s\n" % cc, encoding="utf-8")
    os.environ["OPENCLAW_ROOT"] = str(root)
    return home


class CompanyScope(unittest.TestCase):
    def setUp(self):
        self._saved = {k: os.environ.get(k) for k in ENV_KEYS}
        for k in ENV_KEYS:
            os.environ.pop(k, None)
        self.addCleanup(self._restore)

    def _restore(self):
        for k, v in self._saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def test_two_companies_with_a_video_team_each_is_a_hold(self):
        home = _board([("a-video", "video", "Video", "co-a", None),
                       ("b-video", "video", "Video", "co-b", None)])
        self.addCleanup(shutil.rmtree, home, True)
        self.assertEqual(cc_workspace.workspace(), "",
                         "two companies' video teams must hold, not pick a side")

    def test_configured_identity_picks_its_own_live_row(self):
        home = _board([("own-old", "video", "Video", "co-a", "2020-01-01"),
                       ("own-new", "video", "Video", "co-a", None),
                       ("foreign", "video", "Video", "co-b", None)])
        self.addCleanup(shutil.rmtree, home, True)
        os.environ["MC_COMPANY_ID"] = "co-a"
        self.assertEqual(cc_workspace.workspace(), "own-new",
                         "own live row wins over own archived and the foreign one")

    def test_archived_own_never_falls_through_to_a_foreign_team(self):
        home = _board([("own-old", "video", "Video", "co-a", "2020-01-01"),
                       ("foreign", "video", "Video", "co-b", None)])
        self.addCleanup(shutil.rmtree, home, True)
        os.environ["MC_COMPANY_ID"] = "co-a"
        self.assertEqual(cc_workspace.workspace(), "",
                         "an archived own team must hold, never borrow the foreign one")

    def test_single_company_box_still_resolves(self):
        home = _board([("only", "video", "Video", "co-only", None)])
        self.addCleanup(shutil.rmtree, home, True)
        self.assertEqual(cc_workspace.workspace(), "only")

    def test_pre_company_schema_keeps_the_old_lookup(self):
        home = _board([("video", "video", "Video")], with_company=False)
        self.addCleanup(shutil.rmtree, home, True)
        self.assertEqual(cc_workspace.workspace(), "video",
                         "a box older than migration 012 has no second company to confuse")

    def test_board_with_only_one_of_the_two_columns_is_a_hold(self):
        for missing in ("archived_at", "company_id"):
            for identity in (None, "co-a"):
                with self.subTest(missing=missing, identity=identity):
                    home = _board([("foreign", "video", "Video", "co-b", None)])
                    self.addCleanup(shutil.rmtree, home, True)
                    con = sqlite3.connect(Path(home) / "ccdata" / "mission-control.db")
                    con.execute("ALTER TABLE workspaces RENAME COLUMN %s TO unused" % missing)
                    con.commit()
                    con.close()
                    os.environ.pop("MC_COMPANY_ID", None)
                    if identity:
                        os.environ["MC_COMPANY_ID"] = identity
                    self.assertEqual(cc_workspace.workspace(), "",
                                     "a half-migrated board must hold, never use the unscoped lookup")

    def test_hand_set_workspace_still_wins(self):
        home = _board([("a-video", "video", "Video", "co-a", None),
                       ("b-video", "video", "Video", "co-b", None)])
        self.addCleanup(shutil.rmtree, home, True)
        os.environ["CC_WORKSPACE"] = "ws-hand-set"
        self.assertEqual(cc_workspace.resolve(), "ws-hand-set")


if __name__ == "__main__":
    unittest.main()
