#!/usr/bin/env python3
"""WS1-b: the CEO extension has the shape OpenClaw accepts (status row A27).

``core-company-convert.py`` wrote ``tools.setdefault("agentToAgent", True)`` on
the CEO's PER-AGENT tools block. That is wrong twice: the live setting is an
object (``enabled``, ``allow``), and per-agent ``tools`` is
``additionalProperties:false`` and rejects ``sessions``/``agentToAgent``
(CHANGELOG v16.1.3; ``build-workforce.py``, ``apply-fleet-standards.sh`` and
``apply-routing-fix.sh`` all emit ``{"enabled": true, "allow": ["*"]}`` on
ROOT ``tools``).

Cases:
  1. a box whose ROOT ``tools.agentToAgent`` is the object form is unchanged,
     every key and value exactly, and nothing is added per agent;
  2. a box missing the key gets the object form on ROOT ``tools``;
  3. the routing keys never appear on any agent's own ``tools`` block;
  4. a second run changes nothing (idempotent);
  5. a value of the wrong type is left exactly as it is;
  6. the item 9 proof shape: only ``tools`` (CEO extension), ``agents`` and
     ``bindings`` may differ; every other section is deep-equal.
"""
import copy
import importlib.util
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
CONVERTER = HERE / "core-company-convert.py"

OBJECT_FORM = {"enabled": True, "allow": ["*"]}


def load_module():
    spec = importlib.util.spec_from_file_location("core_company_convert_a2a", CONVERTER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def cfg_with(entry_tools=None, root_a2a="absent"):
    entry = {"name": "CEO"}
    if entry_tools is not None:
        entry["tools"] = copy.deepcopy(entry_tools)
    cfg = {
        "agents": {"entries": {"main": entry, "dept-x": {"name": "dept-x"}},
                   "ownership": "explicit"},
        "bindings": [{"channel": "telegram", "agentId": "main"}],
        "cron": {"jobs": [{"name": "job-a", "agent": "dept-x"}]},
        "gateway": {"port": 4000},
        "models": {"default": "client-choice"},
    }
    if root_a2a != "absent":
        cfg["tools"] = {"agentToAgent": copy.deepcopy(root_a2a),
                        "profile": {"name": "router"}}
    return cfg


class CeoAgentToAgent(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.module = load_module()

    def assert_no_agent_routing_keys(self, cfg):
        entries = (cfg.get("agents") or {}).get("entries") or {}
        for agent_id, entry in entries.items():
            tools = entry.get("tools") if isinstance(entry, dict) else None
            if not isinstance(tools, dict):
                continue
            for key in ("agentToAgent", "sessions"):
                self.assertNotIn(key, tools, "%s carries per-agent %s" % (agent_id, key))

    def test_1_existing_object_is_unchanged(self):
        for existing in (OBJECT_FORM,
                         {"enabled": False, "allow": ["dept-a", "dept-b"]},
                         {"enabled": True, "allow": ["*"], "extra": {"k": 1}}):
            cfg = cfg_with(root_a2a=existing)
            before = copy.deepcopy(cfg)
            self.module._ensure_ceo(cfg)
            self.assertEqual(cfg["tools"]["agentToAgent"], before["tools"]["agentToAgent"])
            self.assertEqual(cfg["tools"]["profile"], before["tools"]["profile"])
            self.assert_no_agent_routing_keys(cfg)

    def test_2_missing_key_gets_the_object_form(self):
        cfg = cfg_with(root_a2a="absent")
        self.module._ensure_ceo(cfg)
        self.assertEqual(cfg["tools"]["agentToAgent"], OBJECT_FORM)
        self.assertIs(cfg["tools"]["agentToAgent"]["enabled"], True)
        self.assertEqual(cfg["tools"]["agentToAgent"]["allow"], ["*"])
        self.assert_no_agent_routing_keys(cfg)

    def test_2b_tools_block_missing_entirely(self):
        cfg = cfg_with(root_a2a="absent")
        cfg.pop("tools", None)
        self.module._ensure_ceo(cfg)
        self.assertEqual(cfg["tools"]["agentToAgent"], OBJECT_FORM)
        self.assertEqual(cfg["tools"]["sessions"], {"visibility": "all"})
        self.assert_no_agent_routing_keys(cfg)

    def test_3_routing_keys_stay_on_root_even_with_per_agent_tools(self):
        cfg = cfg_with(entry_tools={"allow": ["read"], "deny": ["exec"]},
                       root_a2a="absent")
        self.module._ensure_ceo(cfg)
        self.assertEqual(cfg["agents"]["entries"]["main"]["tools"],
                         {"allow": ["read"], "deny": ["exec"]})
        self.assertEqual(cfg["tools"]["agentToAgent"], OBJECT_FORM)

    def test_4_second_run_changes_nothing(self):
        cfg = cfg_with(root_a2a="absent")
        self.module._ensure_ceo(cfg)
        once = copy.deepcopy(cfg)
        self.module._ensure_ceo(cfg)
        self.assertEqual(cfg, once)

    def test_5_wrong_type_is_left_alone(self):
        for odd in (True, "yes", ["*"], 7):
            cfg = cfg_with(root_a2a=odd)
            before = copy.deepcopy(cfg)
            self.module._ensure_ceo(cfg)
            self.assertEqual(cfg["tools"]["agentToAgent"], before["tools"]["agentToAgent"])
            self.assert_no_agent_routing_keys(cfg)

    def test_6_item_9_proof_shape(self):
        for root_a2a in ("absent", OBJECT_FORM):
            cfg = cfg_with(root_a2a=root_a2a)
            before = copy.deepcopy(cfg)
            self.module._ensure_ceo(cfg)
            for key in before:
                self.assertIn(key, cfg, key)
            for key in set(before) | set(cfg):
                if key in ("tools", "agents", "bindings"):
                    continue
                self.assertEqual(before.get(key), cfg.get(key), key)
            self.assertEqual(before["bindings"], cfg["bindings"])
            self.assertEqual(before["agents"]["entries"]["dept-x"],
                             cfg["agents"]["entries"]["dept-x"])
            self.assertEqual(before["agents"]["ownership"], cfg["agents"]["ownership"])


class CeoRenameSuffix(unittest.TestCase):
    """Z30 D2: _rename_ceo keeps an owner suffix on a personalised default."""

    @classmethod
    def setUpClass(cls):
        cls.module = load_module()

    def test_personalised_ceo_survives_empty_state_names(self):
        cfg = {"agents": {"entries": {"main": {"name": "CEO / Master Orchestrator - Ava"}}}}
        ret = self.module._rename_ceo(cfg, {"company": {"agentNames": {}}})
        self.assertEqual(ret, "")
        self.assertEqual(cfg["agents"]["entries"]["main"]["name"],
                         "CEO / Master Orchestrator - Ava")

    def test_bare_ceo_refreshes_to_state_name(self):
        cfg = {"agents": {"entries": {"main": {"name": "CEO / Master Orchestrator"}}}}
        ret = self.module._rename_ceo(cfg, {"company": {"agentNames": {"ceo": "Ava"}}})
        self.assertEqual(ret, "CEO / Master Orchestrator")
        self.assertEqual(cfg["agents"]["entries"]["main"]["name"],
                         "CEO / Master Orchestrator - Ava")


if __name__ == "__main__":
    unittest.main(verbosity=2)
