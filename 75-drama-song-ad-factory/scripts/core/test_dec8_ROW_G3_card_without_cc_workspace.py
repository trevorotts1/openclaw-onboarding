"""ROW-G3 / G12: Skill 75's approval cards work without a hand-set CC_WORKSPACE.

WS15-b: `CC_WORKSPACE` is not set on any box, so `_card_outbox` / `ensure_campaign`
always skipped the card path and a reply of "YES" to a paused card answered
"nothing is waiting". On the branch, with the variable unset and a stand-in
Command Center reachable at cc_sync's base URL, one approval produces one card;
with no Command Center the box behaves exactly as today (chat only, no error).

Stub board only: `cc_sync.Outbox._http_sender` is swapped for a recorder, and
`cc_workspace._get` is fed the board's own rows. No network, no real Command
Center, empty HOME.

Run: HOME=$(mktemp -d) python3 test_dec8_ROW_G3_card_without_cc_workspace.py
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

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import approval_send as AS   # noqa: E402
import cc_workspace          # noqa: E402

SKILL_ROOT = HERE.parents[1]
BRIDGE = SKILL_ROOT / "shared-bridge" / "studio_bridge.py"

#: A box's own board rows, as GET /api/workspaces returns them: the Skill 75
#: adapter files every campaign under department "video".
VIDEO_WS = {"id": "ws-video-1", "slug": "video", "name": "Video"}
OTHER_WS = {"id": "ws-sales-1", "slug": "sales-partnerships", "name": "Sales"}


class Board:
    """A stub Command Center: records every call, answers by path."""

    def __init__(self):
        self.calls = []

    def __call__(self, method, path, payload):
        self.calls.append((method, path, payload))
        if method == "POST" and path == "/api/ad-campaigns":
            return 201, {"parent_id": "epic-1", "stages": []}
        if method == "PATCH" and path.startswith("/api/ad-campaigns/"):
            return 200, {"ok": True}
        return 200, {}


def _run(tmp_path, order_id="run-row-g3"):
    run = tmp_path / "run"
    (run / "control").mkdir(parents=True)
    (run / "control" / "studio-order.json").write_text(
        json.dumps({"order_id": order_id}), "utf-8")
    return str(run)


def _file(tmp_path, name):
    p = tmp_path / name
    p.write_bytes(b"x")
    return str(p)


class CardWithoutCCWorkspace(unittest.TestCase):
    def setUp(self):
        self._saved = dict(os.environ)
        os.environ.pop("CC_WORKSPACE", None)
        self._tmp = Path(self._saved.get("TMPDIR") or "/tmp")
        import tempfile
        self.tmp_path = Path(tempfile.mkdtemp(dir=str(self._tmp)))
        os.environ["CC_OUTBOX_DIR"] = str(self.tmp_path / "outbox")
        self.board = Board()
        import cc_sync
        self._orig_sender = cc_sync.Outbox._http_sender
        board = self.board
        cc_sync.Outbox._http_sender = lambda _self, m, p, b: board(m, p, b)
        # the board rows the resolver reads, through the module's own seam
        self._orig_get = cc_workspace._get

    def tearDown(self):
        import cc_sync
        cc_sync.Outbox._http_sender = self._orig_sender
        cc_workspace._get = self._orig_get
        os.environ.clear()
        os.environ.update(self._saved)

    def test_unset_variable_and_a_board_makes_one_card(self):
        """One approval produces one campaign card on a board that reports video."""
        cc_workspace._get = lambda path: [VIDEO_WS, OTHER_WS]
        run = _run(self.tmp_path)
        result = AS.send_approval_request(
            run, "song", "Which of these three songs do you want?",
            media=[_file(self.tmp_path, "s1.mp3")], runner=lambda argv: {"ok": True},
            channel="telegram", target="900100200")
        self.assertTrue(result["ok"])
        self.assertEqual(result["card_parked"], "ok")
        creates = [c for c in self.board.calls
                   if c[0] == "POST" and c[1] == "/api/ad-campaigns"]
        self.assertEqual(len(creates), 1)
        self.assertNotIn("CC_WORKSPACE", os.environ)

    def test_pick_uses_the_video_workspace_not_a_guess(self):
        self.assertEqual(cc_workspace.pick([OTHER_WS, VIDEO_WS]), "ws-video-1")
        # nothing named video and nothing drama-like: no answer, never a guess
        self.assertEqual(cc_workspace.pick([OTHER_WS]), "")
        self.assertEqual(cc_workspace.pick([]), "")

    def test_no_board_means_chat_only_no_error(self):
        """No Command Center: today's behaviour, the chat ask goes out unchanged."""
        cc_workspace._get = lambda path: None      # unreachable / no Command Center
        run = _run(self.tmp_path)
        result = AS.send_approval_request(
            run, "song", "Which of these three songs do you want?",
            media=[_file(self.tmp_path, "s2.mp3")], runner=lambda argv: {"ok": True},
            channel="telegram", target="900100200")
        self.assertTrue(result["ok"])
        self.assertEqual(result["card_parked"], "skipped")
        self.assertEqual(self.board.calls, [])

    def test_an_explicit_workspace_still_wins(self):
        os.environ["CC_WORKSPACE"] = "ws-set-by-hand"
        cc_workspace._get = lambda path: [VIDEO_WS]
        self.assertEqual(cc_workspace.resolve_workspace(), "ws-set-by-hand")


class BridgeHonoursTheSameRule(unittest.TestCase):
    """studio_bridge.ensure_campaign reads the same resolver (G12 second copy)."""

    def test_bridge_source_reads_the_resolver(self):
        src = BRIDGE.read_text("utf-8")
        self.assertIn("from cc_workspace import resolve_workspace", src)
        # the old gate is gone: no bare "no CC_WORKSPACE -> return None"
        self.assertNotIn('if not (os.environ.get("CC_WORKSPACE") or "").strip():\n        return None',
                         src)
        out = subprocess.run([sys.executable, "-c", "import ast,sys;ast.parse(open(sys.argv[1]).read())",
                              str(BRIDGE)], capture_output=True, text=True)
        self.assertEqual(out.returncode, 0, out.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
