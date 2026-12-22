#!/usr/bin/env python3
"""Completion path accepts a kept client front door as the owner channel.

    python3 -I test_core_ceo_front_door_kept.py

Every fixture is a cfg dict: no box, no gateway, no disk read.

  - Maria shape: CEO dept-master-orchestrator live, owner-channel Telegram
    binding to dept-executive-office (live, NOT in KEPT_IDS) and keptAgents
    records it -> completion_path True for every head, problems() has no
    completion-path owner-channel item. Fails on 4769fd94f.
  - Beverly shape: wildcard (type route, accountId "*") Telegram binding to
    kept dept-va-shynmar, CEO main live -> completion_path True, owner via
    the front door.
  - control: owner binding to a live agent not kept -> still False.
  - control: kept id recorded but not live -> still False.
  - repair_cfg never re-points a binding whose target is a named keep.
"""
import importlib.util
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))


def _load(name, filename):
    spec = importlib.util.spec_from_file_location(name, str(HERE / filename))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


roster = _load("fd_roster", "core_roster.py")
repair = _load("fd_repair", "core_ceo_repair.py")

TABLE = roster.department_table()
HEADS = sorted(str(d.get("agent") or "dept-%s" % k) for k, d in TABLE["departments"].items())
TOOLS = {"agentToAgent": {"enabled": True, "allow": ["*"]}, "sessions": {"visibility": "all"}}


def cfg_with(extra=None, bindings=()):
    entries = {h: {"name": "Head Of %s" % h, "subagents": {"allowAgents": ["*"]}} for h in HEADS}
    entries["dept-master-orchestrator"] = {"name": "CEO / Master Orchestrator",
                                           "subagents": {"allowAgents": ["*"]}}
    entries.update(extra or {})
    return {"agents": {"entries": entries, "ownership": "explicit"},
            "bindings": list(bindings), "tools": TOOLS}


class FrontDoorKept(unittest.TestCase):
    def test_maria_shape_kept_front_door_satisfies_completion_path(self):
        cfg = cfg_with({"dept-executive-office": {"name": "Executive Office",
                                                  "subagents": {"allowAgents": ["*"]}}},
                       [{"agentId": "dept-executive-office", "match": {"channel": "telegram", "accountId": "default"}},
                        {"agentId": "dept-executive-office", "match": {"channel": "telegram", "accountId": "*"}}])
        state = {"keptAgents": [{"id": "dept-executive-office", "reason": "client front door",
                                 "by": "operator", "utc": "2026-12-22T00:00:00Z"}]}
        self.assertEqual(roster.resolve_ceo_id(cfg), "dept-master-orchestrator")
        for head in HEADS:
            ok, why = repair.completion_path(cfg, head, state=state)
            self.assertTrue(ok, "%s: %s" % (head, why))
        self.assertEqual([p for p in repair.problems(cfg, state) if "completion-path" in p], [])
        msgs = repair.completion_messages(cfg, "dept-creative-media", "card-1", state=state)
        self.assertEqual(msgs[1]["channel"], "telegram")
        self.assertEqual(msgs[1]["via"], "dept-executive-office")
        # state as a callable is read the same way
        self.assertTrue(repair.completion_path(cfg, "dept-creative-media", state=lambda: state)[0])

    def test_beverly_shape_wildcard_route_binding_to_kept_front_door(self):
        cfg = {"agents": {"entries": {
                   "main": {"name": "CEO / Master Orchestrator", "subagents": {"allowAgents": ["*"]}},
                   "dept-creative-media": {"name": "Head Of Creative", "subagents": {"allowAgents": ["*"]}},
                   "dept-va-shynmar": {"name": "Va Shynmar"}}},
               "bindings": [{"type": "route", "agentId": "dept-va-shynmar",
                             "match": {"channel": "telegram", "accountId": "*"}}],
               "tools": TOOLS}
        state = {"keptAgents": [{"id": "dept-va-shynmar", "reason": "client VA front door"}]}
        ok, why = repair.completion_path(cfg, "dept-creative-media", state=state)
        self.assertTrue(ok, why)
        msgs = repair.completion_messages(cfg, "dept-creative-media", "card-1", state=state)
        self.assertEqual([m["to"] for m in msgs], ["ceo-session", "owner"])
        self.assertEqual(msgs[1]["via"], "dept-va-shynmar")
        self.assertEqual(msgs[1]["account"], "*")

    def test_control_owner_binding_to_non_kept_agent_still_fails(self):
        cfg = cfg_with({"dept-sales": {"name": "Sales", "subagents": {"allowAgents": ["*"]}}},
                       [{"agentId": "dept-sales", "match": {"channel": "telegram"}}])
        state = {"keptAgents": [{"id": "dept-executive-office", "reason": "elsewhere"}]}
        ok, why = repair.completion_path(cfg, "dept-creative-media", state=state)
        self.assertFalse(ok)
        self.assertIn("no owner-channel binding reaches the CEO", why)

    def test_control_kept_id_not_live_still_fails(self):
        cfg = cfg_with(None, [{"agentId": "dept-executive-office", "match": {"channel": "telegram"}}])
        state = {"keptAgents": [{"id": "dept-executive-office", "reason": "recorded but gone"}]}
        ok, why = repair.completion_path(cfg, "dept-creative-media", state=state)
        self.assertFalse(ok)
        self.assertIn("no owner-channel binding reaches the CEO", why)

    def test_kept_id_matches_with_or_without_dept_prefix_and_named_account_is_not_owner(self):
        cfg = cfg_with({"dept-executive-office": {"name": "Executive Office"}},
                       [{"agentId": "dept-executive-office", "match": {"channel": "telegram", "accountId": "*"}}])
        # keptAgents stored as the bare slug still names the live dept- id
        state = {"keptAgents": [{"id": "executive-office", "reason": "stored bare"}]}
        self.assertTrue(repair.completion_path(cfg, "dept-creative-media", state=state)[0])
        # a named account is a side channel, never the owner's
        named = cfg_with({"dept-executive-office": {"name": "Executive Office"}},
                         [{"agentId": "dept-executive-office", "match": {"channel": "telegram", "accountId": "jordan"}}])
        self.assertFalse(repair.completion_path(named, "dept-creative-media", state=state)[0])

    def test_repair_cfg_never_repoints_a_named_keep_front_door(self):
        cfg = cfg_with({"dept-executive-office": {"name": "Executive Office"}},
                       [{"agentId": "dept-executive-office", "match": {"channel": "telegram", "accountId": "*"}}])
        state = {"keptAgents": [{"id": "dept-executive-office", "reason": "client front door"}]}
        repair.repair_cfg(cfg, state)
        self.assertEqual(cfg["bindings"][0]["agentId"], "dept-executive-office")
        # a head binding with no keep is still re-pointed at the CEO (old behaviour)
        cfg2 = cfg_with(None, [{"agentId": "dept-creative-media", "match": {"channel": "telegram"}}])
        repair.repair_cfg(cfg2, {})
        self.assertEqual(cfg2["bindings"][0]["agentId"], "dept-master-orchestrator")
        # a head id recorded as a keep is left alone too
        cfg3 = cfg_with(None, [{"agentId": "dept-creative-media", "match": {"channel": "telegram"}}])
        repair.repair_cfg(cfg3, {"keptAgents": [{"id": "dept-creative-media", "reason": "named keep"}]})
        self.assertEqual(cfg3["bindings"][0]["agentId"], "dept-creative-media")


if __name__ == "__main__":
    unittest.main(verbosity=2)
