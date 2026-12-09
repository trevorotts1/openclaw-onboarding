#!/usr/bin/env python3
"""DEC8 G12 -- Skill 75's approval cards work without a hand-set CC_WORKSPACE.

The order (Trevor, F11): one shared approval record for Skill 75 -- approve in
chat or on the card. The audit found the card half was skipped whenever the
`CC_WORKSPACE` environment value was empty, and it is empty on the operator Mac,
so no approval there ever produced a card.

These fixtures prove the G12 change in scripts/core/cc_workspace.py and its two
call sites (approval_send.py `_card_outbox`, studio_bridge.py
`ensure_campaign`):

  a. `cc_workspace.workspace()` finds the box's own Command Center through the
     `dir=` line of `<root>/skills/.command-center-state`, opens its own database
     read-only, and returns the Skill 75 department's (`video`) workspace id;
  b. with the variable UNSET and a stand-in Command Center, one approval ask
     produces ONE card (the WS15-b acceptance test);
  c. with NO Command Center at all, the ask goes out in chat only, with no
     error and nothing written anywhere;
  d. a hand-set CC_WORKSPACE still wins and the Command Center is never
     consulted.

Run: python3 test_dec8_G12_approval_card_default.py   (pytest-collectable)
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

import importlib.util
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

CORE = Path(__file__).resolve().parent                       # scripts/core
SKILL_ROOT = CORE.parent.parent                             # 75-drama-song-ad-factory
sys.path.insert(0, str(CORE))                               # batch.py's flat imports

import cc_workspace                                         # noqa: E402
import approval_send as AS                                  # noqa: E402

WS = "ws-g12"


def _tmp(case, prefix="g12-"):
    d = tempfile.mkdtemp(prefix=prefix, dir=os.environ.get("TMPDIR") or None)
    case.addCleanup(lambda: __import__("shutil").rmtree(d, ignore_errors=True))
    return d


def _board(home, workspaces=(("video", "video", "Video"), ("sales", "sales", "Sales"))):
    """A stand-in Command Center: <home>/cc with its own .env.local DATABASE_PATH
    and a workspaces table; <home>/.openclaw/skills/.command-center-state names it."""
    cc = Path(home) / "cc"
    (cc / "src").mkdir(parents=True)
    data = Path(home) / "ccdata"
    data.mkdir()
    db = data / "mission-control.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE workspaces (id TEXT PRIMARY KEY, slug TEXT, name TEXT)")
    con.executemany("INSERT INTO workspaces VALUES (?,?,?)", workspaces)
    con.commit()
    con.close()
    (cc / ".env.local").write_text("DATABASE_PATH=%s\n" % db, encoding="utf-8")
    root = Path(home) / ".openclaw"
    (root / "skills").mkdir(parents=True)
    (root / "skills" / ".command-center-state").write_text(
        "state=current\ndir=%s\n" % cc, encoding="utf-8")
    return root


class NoBoardHome(unittest.TestCase):
    """b: CC_WORKSPACE unset, a stand-in Command Center present -> one card."""

    def setUp(self):
        self.home = _tmp(self)
        self.root = _board(self.home)
        self._saved = {k: os.environ.get(k) for k in
                       ("CC_WORKSPACE", "OPENCLAW_ROOT", "CC_OUTBOX_DIR", "HOME")}
        os.environ.pop("CC_WORKSPACE", None)
        os.environ["OPENCLAW_ROOT"] = str(self.root)
        os.environ["CC_OUTBOX_DIR"] = self.home
        os.environ["HOME"] = self.home

        def restore():
            for k, v in self._saved.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
        self.addCleanup(restore)

    def test_resolver_finds_the_boxes_own_workspace(self):
        self.assertEqual(cc_workspace.workspace(), "video")
        self.assertEqual(cc_workspace.resolve(), "video",
                         "an unset CC_WORKSPACE resolves the box's own row")

    def test_env_value_still_wins(self):
        os.environ["CC_WORKSPACE"] = "ws-hand-set"
        self.assertEqual(cc_workspace.resolve(), "ws-hand-set")

    def test_one_approval_produces_one_card(self):
        calls = []

        def sender(method, path, payload):
            calls.append((method, path, payload))
            if method == "POST" and path == "/api/ad-campaigns":
                return 201, {"parent_id": "epic-g12", "stages": [
                    {"slug": "music", "id": "task-music", "status": "backlog"}]}
            if method == "GET" and path.startswith("/api/ad-campaigns/"):
                return 200, {"cards": [], "card_questions": []}
            return 200, {"ok": True}

        import cc_sync
        saved = cc_sync.Outbox._http_sender
        cc_sync.Outbox._http_sender = lambda self, m, p, b: sender(m, p, b)
        self.addCleanup(setattr, cc_sync.Outbox, "_http_sender", saved)

        from choice_card.intake_card import delivery_outbox as DO
        run = Path(self.home) / "run"
        (run / "control").mkdir(parents=True)
        DO.save_origin(str(run), DO.origin_record(channel="telegram",
                                                 conversation_id="900100200"))
        media = Path(self.home) / "s1.mp3"
        media.write_bytes(b"x")

        sent = AS.send_approval_request(
            run, "song", "Which of these three songs do you want?",
            media=[str(media)], runner=lambda argv: {"ok": True},
            channel="telegram", target="900100200")
        self.assertTrue(sent["ok"])
        self.assertEqual(sent["card_parked"], "ok",
                         "the card is parked with CC_WORKSPACE unset (G12)")
        creates = [c for c in calls if c[1] == "/api/ad-campaigns"]
        self.assertEqual(len(creates), 1, "exactly one card was created")
        self.assertEqual(creates[0][2].get("workspace"), "video",
                         "the box's own Skill 75 workspace was bound")


class NoCommandCenterAtAll(unittest.TestCase):
    """c: nothing on the box -> chat only, no error, nothing written."""

    def setUp(self):
        self.home = _tmp(self)
        (Path(self.home) / ".openclaw" / "skills").mkdir(parents=True)
        self._saved = {k: os.environ.get(k) for k in
                       ("CC_WORKSPACE", "OPENCLAW_ROOT", "CC_OUTBOX_DIR", "HOME")}
        os.environ.pop("CC_WORKSPACE", None)
        os.environ["OPENCLAW_ROOT"] = str(Path(self.home) / ".openclaw")
        os.environ["CC_OUTBOX_DIR"] = self.home
        os.environ["HOME"] = self.home

        def restore():
            for k, v in self._saved.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
        self.addCleanup(restore)

    def test_chat_only_no_error(self):
        self.assertEqual(cc_workspace.workspace(), "")
        from choice_card.intake_card import delivery_outbox as DO
        run = Path(self.home) / "run"
        (run / "control").mkdir(parents=True)
        DO.save_origin(str(run), DO.origin_record(channel="telegram",
                                                 conversation_id="900100300"))
        media = Path(self.home) / "s1.mp3"
        media.write_bytes(b"x")
        sent = AS.send_approval_request(
            run, "song", "Which of these three songs do you want?",
            media=[str(media)], runner=lambda argv: {"ok": True},
            channel="telegram", target="900100300")
        self.assertTrue(sent["ok"], "the chat ask still goes out")
        self.assertEqual(sent["card_parked"], "skipped",
                         "no board -> skipped, exactly as before G12")


class BridgeEnsureCampaign(unittest.TestCase):
    """The bridge half: ensure_campaign uses the box's own workspace too."""

    def test_bridge_card_workspace_without_env(self):
        home = _tmp(self)
        root = _board(home)
        saved = {k: os.environ.get(k) for k in ("CC_WORKSPACE", "OPENCLAW_ROOT", "HOME")}
        os.environ.pop("CC_WORKSPACE", None)
        os.environ["OPENCLAW_ROOT"] = str(root)
        os.environ["HOME"] = home

        def restore():
            for k, v in saved.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
        self.addCleanup(restore)

        spec = importlib.util.spec_from_file_location(
            "g12_studio_bridge",
            SKILL_ROOT / "shared-bridge" / "studio_bridge.py")
        sb = importlib.util.module_from_spec(spec)
        sys.modules["g12_studio_bridge"] = sb
        spec.loader.exec_module(sb)
        self.assertEqual(sb._card_workspace(str(SKILL_ROOT)), "video")

    def test_bridge_card_workspace_with_no_board(self):
        home = _tmp(self)
        (Path(home) / ".openclaw" / "skills").mkdir(parents=True)
        saved = {k: os.environ.get(k) for k in ("CC_WORKSPACE", "OPENCLAW_ROOT", "HOME")}
        os.environ.pop("CC_WORKSPACE", None)
        os.environ["OPENCLAW_ROOT"] = str(Path(home) / ".openclaw")
        os.environ["HOME"] = home

        def restore():
            for k, v in saved.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
        self.addCleanup(restore)

        spec = importlib.util.spec_from_file_location(
            "g12_studio_bridge_noboard",
            SKILL_ROOT / "shared-bridge" / "studio_bridge.py")
        sb = importlib.util.module_from_spec(spec)
        sys.modules["g12_studio_bridge_noboard"] = sb
        spec.loader.exec_module(sb)
        self.assertEqual(sb._card_workspace(str(SKILL_ROOT)), "")
        self.assertIsNone(sb.ensure_campaign(str(SKILL_ROOT), "order-x", "t"),
                          "no board answers None, never raises")


if __name__ == "__main__":
    unittest.main(verbosity=2)
