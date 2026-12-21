#!/usr/bin/env python3
"""Item 42: sessions list must pass --all-agents (multi-agent OpenClaw 2026.12.x).

Fake ``openclaw`` is injected via _openclaw/_run; no live box. Cases:
  new     multi-agent build: bare list is rc=1 "Pass --agent or --all-agents",
          the --all-agents list works -> activity read, no 300 s stall.
  old     build without the flag: unknown option -> falls back to bare list.
  broken  a real failure (rc=1, other text) still fails: returns None
          (unreadable) after the wait budget, never "nobody active".
"""
import importlib.util
import json
import unittest
from pathlib import Path

SPEC = importlib.util.spec_from_file_location(
    "conv_i42", str(Path(__file__).resolve().parent / "core-company-convert.py"))
conv = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(conv)

ROWS = json.dumps({"sessions": [{"agentId": "dept-a", "updatedAt": 1_900_000_000_000}]})
MULTI = ('Multiple agents are configured, but session-store selection has no '
         'explicit owner. Pass --agent or --all-agents')


class SessionsAllAgents(unittest.TestCase):
    def run_with(self, fake):
        calls = []

        def _run(args, timeout=120, env_extra=None):
            calls.append(list(args))
            return fake(args)
        saved = (conv._openclaw, conv._run, conv.GATEWAY_WAIT_SECONDS,
                 conv.GATEWAY_WAIT_INTERVAL)
        conv._openclaw, conv._run = (lambda: "openclaw"), _run
        conv.GATEWAY_WAIT_SECONDS, conv.GATEWAY_WAIT_INTERVAL = 0.2, 0.05
        try:
            return conv._session_last_activity(), calls
        finally:
            (conv._openclaw, conv._run, conv.GATEWAY_WAIT_SECONDS,
             conv.GATEWAY_WAIT_INTERVAL) = saved

    def test_multi_agent_build_reads_with_all_agents(self):
        def fake(a):
            return (0, ROWS) if "--all-agents" in a else (1, MULTI)
        got, calls = self.run_with(fake)
        self.assertEqual(got, {"dept-a": 1_900_000_000.0})
        self.assertEqual(len(calls), 1)
        self.assertIn("--all-agents", calls[0])

    def test_old_build_falls_back_to_bare_list(self):
        def fake(a):
            return (1, "error: unknown option '--all-agents'") if "--all-agents" in a else (0, ROWS)
        got, calls = self.run_with(fake)
        self.assertIn("dept-a", got)
        self.assertEqual(calls[-1], ["openclaw", "sessions", "list", "--json"])

    def test_real_failure_still_unreadable(self):
        got, calls = self.run_with(lambda a: (1, "gateway closed (1006)"))
        self.assertIsNone(got)
        self.assertTrue(all("--all-agents" in c for c in calls))

    def test_list_cut_off_inside_window_is_unreadable(self):
        # 12.16 caps the list at 100 newest rows (hasMore). Cut off inside the
        # 15-min window, a busy agent may be missing: must not read as idle.
        import time
        now_ms = int(time.time() * 1000)
        doc = {"hasMore": True, "sessions": [
            {"agentId": "dept-a", "updatedAt": now_ms - 60_000}]}
        got, _ = self.run_with(lambda a: (0, json.dumps(doc)))
        self.assertIsNone(got)
        doc["sessions"].append({"agentId": "dept-b", "updatedAt": now_ms - 3_600_000})
        got, _ = self.run_with(lambda a: (0, json.dumps(doc)))
        self.assertEqual(set(got), {"dept-a", "dept-b"})

    def test_unreadable_marks_every_agent_active(self):
        saved = conv._session_last_activity
        conv._session_last_activity = lambda: None
        try:
            active, unreadable = conv._active_recently(["x", "y"])
        finally:
            conv._session_last_activity = saved
        self.assertEqual((active, unreadable), ({"x", "y"}, True))


if __name__ == "__main__":
    unittest.main()
