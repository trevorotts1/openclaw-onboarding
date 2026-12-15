#!/usr/bin/env python3
"""The CEO is the MAIN agent, above the eleven departments (Trevor, Dec 15).

  1. department-groups.json declares the CEO as a top-level role outside the
     eleven departments, routing to every department head.
  2. A box with main + old department agents ends with main intact (not folded,
     not rebound, own bindings unchanged), the CEO's old agent folded into main,
     and exactly the eleven department heads in the expected roster.
  3. A box already consolidated WITHOUT main gets it restored: default, routing
     to all eleven heads, its old bindings back, from its saved copy first.
  4. A present main is never replaced; a client's own default stands.
"""
import copy
import importlib.util
import json
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent


def _load(name, file):
    spec = importlib.util.spec_from_file_location(name, HERE / file)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


conv = _load("ceo_conv", "core-company-convert.py")
roster = _load("ceo_roster", "core_roster.py")
TABLE = json.loads((HERE.parent / "department-groups.json").read_text(encoding="utf-8"))
HEADS = sorted(d["agent"] for d in TABLE["departments"].values())
STATE = {"interviewComplete": True, "departments": []}


def _plan(entries, bindings):
    cfg = {"agents": {"entries": copy.deepcopy(entries)}, "bindings": bindings,
           "cron": {"jobs": []}}
    return roster.roster(copy.deepcopy(STATE), config=cfg, jobs=[], bindings=bindings)


class CeoMainAgent(unittest.TestCase):
    def test_1_ceo_is_top_level_outside_the_eleven(self):
        ceo = TABLE["ceo"]
        self.assertEqual(len(TABLE["departments"]), 11)
        self.assertEqual(ceo["id"], "main")
        self.assertNotIn("main", TABLE["departments"])
        self.assertIs(ceo["default"], True)
        self.assertEqual(ceo["routes_to"], HEADS)
        self.assertIn("leadership-planning", TABLE["departments"])  # still one of the 11

    def test_2_old_box_main_intact_and_eleven_heads(self):
        entries = {"main": {"name": "Boss", "default": True},
                   "dept-ai-ceo": {"workspace": "/x/ai-ceo"},
                   "dept-marketing": {"workspace": "/x/m"}}
        own = {"match": {"channel": "telegram", "accountId": "owner"}, "agentId": "main"}
        old = {"match": {"channel": "buzz", "accountId": "c"}, "agentId": "dept-ai-ceo"}
        out = _plan(entries, [own, old])
        folds = {r["id"]: r["head"] for r in out["fold"]}
        self.assertEqual(folds["dept-ai-ceo"], "main")
        self.assertNotIn("main", folds)
        self.assertEqual([r["agent"] for r in out["move_bindings"]
                          if r["agent"] == "main"], [])
        heads = [a for a in out["expected_agents"] if a in HEADS]
        self.assertEqual(sorted(heads), HEADS)
        self.assertEqual(len(heads), 11)
        self.assertIn("main", out["expected_agents"])
        self.assertIs(out["ceo"]["default"], True)
        self.assertEqual(out["ceo"]["routes_to"], HEADS)

    def test_3_consolidated_box_without_main_is_restored(self):
        cfg = {"agents": {"entries": {h: {"name": h} for h in HEADS}},
               "bindings": [{"match": {"channel": "buzz", "accountId": "c"},
                             "agentId": "dept-leadership-planning"},
                            {"match": {"channel": "buzz", "accountId": "x"},
                             "agentId": "dept-sales-partnerships"}]}
        key = conv._binding_key(cfg["bindings"][0])
        rebind = [{"index": 0, "key": key, "to": "dept-leadership-planning"}]
        fresh = {"name": "CEO / Master Orchestrator", "default": True,
                 "subagents": {"allowAgents": ["*"]}}
        note = conv._restore_main_cfg(cfg, None, fresh, rebind)
        self.assertTrue(note.startswith("restored:template"))
        main = cfg["agents"]["entries"]["main"]
        self.assertIs(main["default"], True)
        self.assertEqual(main["subagents"]["allowAgents"], ["*"])
        self.assertEqual(cfg["bindings"][0]["agentId"], "main")
        self.assertEqual(cfg["bindings"][1]["agentId"], "dept-sales-partnerships")
        text = conv._ceo_routing_text()
        for dept in TABLE["departments"].values():
            self.assertIn("`%s`" % dept["agent"], text)

    def test_3b_saved_copy_wins_over_template(self):
        cfg = {"agents": {"entries": {"dept-x": {}}}}
        saved = {"name": "My Boss", "workspace": "/mine", "model": {"primary": "m"}}
        conv._restore_main_cfg(cfg, saved, {"name": "template"}, [])
        main = cfg["agents"]["entries"]["main"]
        self.assertEqual((main["name"], main["workspace"]), ("My Boss", "/mine"))
        self.assertIs(main["default"], True)

    def test_4_present_main_never_replaced(self):
        cfg = {"agents": {"entries": {"main": {"name": "Mine", "default": True},
                                      "dept-ai-ceo": {}}}}
        before = copy.deepcopy(cfg)
        self.assertEqual(conv._restore_main_cfg(cfg, None, {"name": "t"}, []), "")
        self.assertEqual(cfg, before)
        # a shipped department holding default gives it to main; custom stays put
        cfg = {"agents": {"entries": {"main": {"name": "Mine"},
                                      "dept-sales-partnerships": {"default": True}}}}
        conv._restore_main_cfg(cfg, None, {}, [])
        self.assertIs(cfg["agents"]["entries"]["main"]["default"], True)
        self.assertNotIn("default", cfg["agents"]["entries"]["dept-sales-partnerships"])
        cfg = {"agents": {"entries": {"main": {"name": "Mine"}, "mine": {"default": True}}}}
        conv._restore_main_cfg(cfg, None, {}, [])
        self.assertNotIn("default", cfg["agents"]["entries"]["main"])


if __name__ == "__main__":
    unittest.main()
