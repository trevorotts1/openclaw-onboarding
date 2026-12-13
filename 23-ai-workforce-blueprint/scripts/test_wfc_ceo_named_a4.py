#!/usr/bin/env python3
"""DEC8 row A4: the main agent is the CEO and is named so.

The audit's gap: "Main" is registered as ``Main``, and nothing this build runs
ever names it. This test pins the one rule that closes it without touching a
client's own choice (row A16):

  1. a name this build itself writes (``Main``, ``CEO``, an empty name) is
     replaced with ``CEO / Master Orchestrator`` or ``CEO / Master Orchestrator - <given>``;
  2. a name the client set is left exactly as it is, and nothing is recorded;
  3. the replaced name is returned once, so the receipt can restore it and
     ``--rollback`` puts it back;
  4. a second run changes nothing;
  5. the controls write is unchanged: the name and the controls are one write.

On ``main`` the functions do not exist, so every case fails at the call.
"""
import copy
import importlib.util
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
CONVERTER = HERE / "core-company-convert.py"

def load_module():
    spec = importlib.util.spec_from_file_location("core_company_convert_a4", CONVERTER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

def cfg_with(name):
    return {
        "agents": {"entries": {"main": {"name": name},
                               "dept-x": {"name": "dept-x"}},
                   "ownership": "explicit"},
        "tools": {"agentToAgent": {"enabled": True, "allow": ["*"]}},
        "bindings": [{"channel": "telegram", "agentId": "main"}],
        "gateway": {"port": 4000},
    }

class CeoNamed(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.module = load_module()

    def write(self, name, state=None):
        cfg = cfg_with(name)
        seen = []
        self.module._ceo_write(cfg, state or {}, seen)
        return cfg, seen

    def test_1_shipped_default_main_is_named_ceo(self):
        cfg, seen = self.write("Main")
        self.assertEqual(cfg["agents"]["entries"]["main"]["name"], "CEO / Master Orchestrator")
        self.assertEqual(seen, ["Main"])

    def test_2_given_name_is_used(self):
        cfg, seen = self.write("Main", {"company": {"agentNames": {"ceo": "Ava"}}})
        self.assertEqual(cfg["agents"]["entries"]["main"]["name"], "CEO / Master Orchestrator - Ava")
        self.assertEqual(seen, ["Main"])

    def test_3_empty_name_is_named_ceo(self):
        cfg, seen = self.write("")
        self.assertEqual(cfg["agents"]["entries"]["main"]["name"], "CEO / Master Orchestrator")
        self.assertEqual(seen, [""])

    def test_4_client_name_is_never_changed(self):
        cfg, seen = self.write("Trevor's CEO")
        self.assertEqual(cfg["agents"]["entries"]["main"]["name"], "Trevor's CEO")
        self.assertEqual(seen, [""])

    def test_5_second_run_changes_nothing(self):
        cfg, seen = self.write("CEO / Master Orchestrator")
        self.assertEqual(cfg["agents"]["entries"]["main"]["name"], "CEO / Master Orchestrator")
        self.assertEqual(seen, [""])

    def test_6_other_agents_are_untouched(self):
        cfg, _ = self.write("Main")
        self.assertEqual(cfg["agents"]["entries"]["dept-x"]["name"], "dept-x")

    def test_7_controls_still_written(self):
        cfg = cfg_with("Main")
        cfg["agents"]["entries"]["main"].pop("subagents", None)
        cfg["tools"] = {}
        self.module._ceo_write(cfg, {}, [])
        self.assertEqual(cfg["agents"]["entries"]["main"]["subagents"],
                         {"allowAgents": ["*"]})
        self.assertEqual(cfg["tools"]["sessions"]["visibility"], "all")
        self.assertEqual(cfg["tools"]["agentToAgent"], {"enabled": True, "allow": ["*"]})

    def test_8_rename_is_returned_once_for_the_receipt(self):
        cfg = cfg_with("Main")
        before = copy.deepcopy(cfg)
        seen = []
        self.module._ceo_write(cfg, {}, seen)
        self.module._ceo_write(cfg, {}, seen)      # a resumed run must not re-record
        self.assertEqual(seen, ["Main"])
        self.assertEqual(before["agents"]["entries"]["main"]["name"], "Main")


if __name__ == "__main__":
    unittest.main(verbosity=2)
