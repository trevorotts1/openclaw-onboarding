#!/usr/bin/env python3
"""bootstrap-payload.py: the start-up payload is measured, and unread is not a pass.

Prove line::

    HOME=$(mktemp -d) python3 -I -B tests/unit/test_bootstrap_payload.py

Every case is a fresh throwaway box on disk, offline:

  p1  a box under both caps exits 0 and prints the one-line summary with the
      real per-agent characters and the box's own caps
  p2  an IDENTITY.md past the per-file cap (the audit's 389,496-character file)
      exits 1 and names the file and the agent
  p3  six files past the total cap exits 1 and marks the agent
  p4  a workspace more than one agent shares is measured ONCE and reported for
      each agent (no double counting)
  p5  a missing config is refused: exit 2, `unread=1`, nothing reported as a pass
  p6  a broken JSON config is refused, not read as empty
  p7  an entry with no workspace is unread, exit 2
  p8  caps are read from the config, never hardcoded: a box that sets 1000/2000
      is judged against 1000/2000
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
TOOL = REPO / "scripts" / "bootstrap-payload.py"

FILES = ("AGENTS.md", "TOOLS.md", "USER.md", "MEMORY.md", "SOUL.md", "IDENTITY.md")


def _write_box(root, agents, per_cap=200000, total_cap=400000, sizes=None):
    """A box: openclaw.json plus each agent's workspace and its six files.

    ``agents`` maps agent id -> workspace name (or None for "no workspace set").
    ``sizes`` maps workspace name -> {filename: characters}; anything not named
    is a short file.
    """
    root = Path(root)
    sizes = sizes or {}
    entries = {}
    for idx, (agent_id, ws_name) in enumerate(agents.items()):
        entry = {"id": agent_id}
        if ws_name is None:
            entries[agent_id] = entry
            continue
        ws = root / ws_name
        ws.mkdir(parents=True, exist_ok=True)
        wsfiles = sizes.get(ws_name, {})
        for name in FILES:
            (ws / name).write_text("x" * wsfiles.get(name, 100), encoding="utf-8")
        entry["workspace"] = str(ws)
        entries[agent_id] = entry
    config = {"agents": {"defaults": {"bootstrapMaxChars": per_cap,
                                      "bootstrapTotalMaxChars": total_cap},
                         "entries": entries}}
    path = root / "openclaw.json"
    path.write_text(json.dumps(config), encoding="utf-8")
    return path


def _run(config_path, *extra):
    env = dict(os.environ)
    env["HOME"] = str(Path(config_path).parent)  # never the real home
    return subprocess.run([sys.executable, "-I", "-B", str(TOOL),
                           "--config", str(config_path)] + list(extra),
                          capture_output=True, text=True, env=env)


class Payload(unittest.TestCase):
    def test_p1_under_caps_exits_zero(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = _write_box(tmp, {"main": "ws-main", "dept-b": "ws-b"})
            r = _run(cfg)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            line = r.stdout.strip().splitlines()[-1]
            self.assertIn("BOOTSTRAP-PAYLOAD:", line)
            self.assertIn("agents=2", line)
            self.assertIn("over=0", line)
            self.assertIn("unread=0", line)
            self.assertIn("total 400000", r.stdout)
            # 6 files x 100 chars each = 600
            self.assertIn("worst_chars=600", line)

    def test_p2_over_per_file_cap_exits_one(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = _write_box(tmp, {"main": "ws-main"},
                             sizes={"ws-main": {"IDENTITY.md": 389496}})
            r = _run(cfg)
            self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
            self.assertIn("main", r.stdout)
            self.assertIn("OVER per-file cap", r.stdout)
            self.assertIn("IDENTITY.md", r.stdout)
            self.assertIn("over=1", r.stdout.strip().splitlines()[-1])

    def test_p3_over_total_cap_exits_one(self):
        with tempfile.TemporaryDirectory() as tmp:
            big = {name: 80000 for name in FILES}  # 480,000 together
            cfg = _write_box(tmp, {"main": "ws-main"}, sizes={"ws-main": big})
            r = _run(cfg)
            self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
            self.assertIn("OVER total cap", r.stdout)
            self.assertIn("over=1", r.stdout.strip().splitlines()[-1])

    def test_p4_shared_workspace_measured_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = _write_box(tmp, {"main": "ws-shared", "dept-b": "ws-shared"})
            r = _run(cfg, "--json")
            self.assertEqual(r.returncode, 0, r.stderr)
            data = json.loads(r.stdout.split("\nBOOTSTRAP-PAYLOAD:")[0])
            # Two agents, one workspace: 600 characters each, counted twice in
            # the per-agent list but the workspace itself was measured once.
            self.assertEqual(data["agent_count"], 2)
            self.assertEqual(data["workspace_count"], 1)
            self.assertEqual([a["chars"] for a in data["agents"]], [600, 600])
            # total_chars sums per agent; the shared files were never re-read.
            self.assertIn("total_chars=1200", r.stdout.strip().splitlines()[-1])

    def test_p5_missing_config_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            r = _run(Path(tmp) / "nope.json")
            self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
            self.assertIn("refused", r.stderr)
            self.assertIn("unread=1", r.stdout)

    def test_p6_broken_config_is_refused_not_empty(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "openclaw.json"
            bad.write_text("{ not json", encoding="utf-8")
            r = _run(bad)
            self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
            self.assertIn("not strict JSON", r.stderr)

    def test_p7_entry_without_workspace_is_unread(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = _write_box(tmp, {"main": "ws-main", "ghost": None})
            r = _run(cfg)
            self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
            self.assertIn("ghost", r.stdout)
            self.assertIn("unread=1", r.stdout.strip().splitlines()[-1])

    def test_p8_caps_read_from_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = _write_box(tmp, {"main": "ws-main"}, per_cap=1000, total_cap=2000,
                             sizes={"ws-main": {"AGENTS.md": 1500}})
            r = _run(cfg, "--json")
            self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
            data = json.loads(r.stdout.split("\nBOOTSTRAP-PAYLOAD:")[0])
            self.assertEqual(data["per_file_cap"], 1000)
            self.assertEqual(data["total_cap"], 2000)
            self.assertEqual(data["cap_source"], "config")
            self.assertEqual(data["agents"][0]["over_file"], ["AGENTS.md"])

    def test_p9_default_caps_when_config_sets_none(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ws = root / "ws-main"
            ws.mkdir()
            for name in FILES:
                (ws / name).write_text("x" * 100, encoding="utf-8")
            cfg = root / "openclaw.json"
            cfg.write_text(json.dumps({"agents": {"entries": {
                "main": {"workspace": str(ws)}}}}), encoding="utf-8")
            r = _run(cfg, "--json")
            self.assertEqual(r.returncode, 0, r.stderr)
            data = json.loads(r.stdout.split("\nBOOTSTRAP-PAYLOAD:")[0])
            self.assertEqual((data["per_file_cap"], data["total_cap"]), (200000, 400000))
            self.assertEqual(data["cap_source"], "default")


if __name__ == "__main__":
    unittest.main(verbosity=2)
