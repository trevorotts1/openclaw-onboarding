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

    # ── Z11: delegation settings survive, and only a successor is written ──
    def _ceo_entry(self, cfg, subagents="absent", model=None):
        entry = cfg["agents"]["entries"]["main"]
        if subagents != "absent":
            entry["subagents"] = copy.deepcopy(subagents)
        if model is not None:
            entry["model"] = model
        return entry

    def test_z11_1_client_subagent_model_and_allowlist_survive(self):
        for allow in (["dept-a"], [], "missing"):
            cfg = cfg_with()
            sub = {"model": "client-choice"} if allow == "missing" \
                else {"allowAgents": allow, "model": "client-choice"}
            self._ceo_entry(cfg, subagents=sub)
            self.module._ensure_ceo(cfg)
            got = cfg["agents"]["entries"]["main"]["subagents"]
            self.assertEqual(got["model"], "client-choice", "client model dropped")
            if allow == "missing":
                self.assertEqual(got["allowAgents"], ["*"], "missing allowAgents filled")
            else:
                self.assertEqual(got["allowAgents"], allow,
                                 "an explicit list (empty included) changed")

    def test_z11_1_missing_differs_from_explicitly_empty(self):
        cfg = cfg_with()
        self._ceo_entry(cfg, subagents={})
        self.module._ensure_ceo(cfg)
        self.assertEqual(cfg["agents"]["entries"]["main"]["subagents"],
                         {"allowAgents": ["*"]})
        cfg2 = cfg_with()
        self._ceo_entry(cfg2, subagents={"allowAgents": []})
        self.module._ensure_ceo(cfg2)
        self.assertEqual(cfg2["agents"]["entries"]["main"]["subagents"]["allowAgents"], [])

    def test_z11_1_explicit_disabled_and_wrong_type_untouched(self):
        for a2a in ({"enabled": False}, {"enabled": False, "allow": ["dept-a"]}, True):
            cfg = cfg_with(root_a2a=a2a)
            self.module._ensure_ceo(cfg)
            self.assertEqual(cfg["tools"]["agentToAgent"], a2a,
                             "communication flipped against an explicit choice")

    def test_z11_2_successor_rewrite_keeps_order_and_dedupes(self):
        cfg = cfg_with(root_a2a={"enabled": True,
                                 "allow": ["dept-old", "dept-keep", "dept-old"]})
        changes = self.module._retarget_delegation(
            cfg, {"dept-old": "dept-head"}, record=True)
        self.assertEqual(cfg["tools"]["agentToAgent"]["allow"], ["dept-head", "dept-keep"])
        self.assertEqual(cfg["tools"]["agentToAgent"]["enabled"], True)
        self.assertEqual(len(changes), 1)
        self.assertEqual(changes[0]["before"], ["dept-old", "dept-keep", "dept-old"])

    def test_z11_2_no_successor_known_keeps_a_dead_target_and_reports_it(self):
        cfg = cfg_with(root_a2a={"enabled": True, "allow": ["dept-gone"]})
        self._ceo_entry(cfg, subagents={"allowAgents": ["dept-gone", "dept-a"]})
        changes = self.module._retarget_delegation(cfg, {"dept-a": "dept-head"})
        self.assertEqual(cfg["tools"]["agentToAgent"]["allow"], ["dept-gone"],
                         "no successor known: the dead target is kept, never widened")
        self.assertEqual(cfg["agents"]["entries"]["main"]["subagents"]["allowAgents"],
                         ["dept-gone", "dept-head"], "order kept, successor in place")
        self.assertEqual([c["path"] for c in changes], ["subagents.allowAgents"])
        report = self.module._reachability_report(cfg, {"dept-a": "dept-head"})
        states = {(c["from"], c["to"]): c["state"] for c in report["conflicts"]}
        self.assertEqual(states[("main", "dept-gone")], "dead-target")
        self.assertEqual(report["ceo"]["allow"], ["dept-gone"])

    def test_z11_2_disabled_and_restricted_are_reported_not_repaired(self):
        cfg = cfg_with(root_a2a={"enabled": False})
        self._ceo_entry(cfg, subagents={"allowAgents": ["dept-x"]})
        report = self.module._reachability_report(cfg)
        self.assertTrue(any(c["state"] == "disabled" and c["to"] == "dept-x"
                            for c in report["conflicts"]))
        cfg2 = cfg_with(root_a2a={"enabled": True, "allow": ["dept-x"]})
        self._ceo_entry(cfg2, subagents={"allowAgents": ["dept-x"]})
        cfg2["agents"]["entries"]["dept-y"] = {"name": "dept-y"}
        report2 = self.module._reachability_report(cfg2)
        self.assertEqual([c["to"] for c in report2["conflicts"]], ["dept-y"],
                         "only the head outside the allow list conflicts")

    def test_z11_2_second_merge_writes_nothing_and_adds_no_wildcard(self):
        cfg = cfg_with(root_a2a={"enabled": True, "allow": ["dept-old", "dept-keep"]})
        self._ceo_entry(cfg, subagents={"allowAgents": ["dept-old"], "model": "m"})
        successors = {"dept-old": "dept-head"}
        self.module._retarget_delegation(cfg, successors)
        once = copy.deepcopy(cfg)
        self.assertEqual(self.module._retarget_delegation(cfg, successors), [])
        self.assertEqual(cfg, once)
        self.assertNotIn("*", cfg["tools"]["agentToAgent"]["allow"])
        self.assertEqual(cfg["agents"]["entries"]["main"]["name"], "CEO")

    def test_z11_3_proof_allows_only_the_successor_move(self):
        before = cfg_with(root_a2a={"enabled": True, "allow": ["dept-old", "keep"]})
        self._ceo_entry(before, subagents={"allowAgents": ["dept-old"], "model": "m"})
        after = copy.deepcopy(before)
        self.module._retarget_delegation(after, {"dept-old": "dept-head"})
        successors = {"dept-old": "dept-head"}
        self.assertTrue(self.module._ceo_tools_only(before, after, successors))
        self.assertFalse(self.module._ceo_tools_only(before, after))
        widened = copy.deepcopy(after)
        widened["tools"]["agentToAgent"]["allow"].append("*")
        self.assertFalse(self.module._ceo_tools_only(before, widened, successors))
        flipped = copy.deepcopy(after)
        flipped["tools"]["agentToAgent"]["enabled"] = False
        self.assertFalse(self.module._ceo_tools_only(before, flipped, successors))
        ok, why = self.module._prove_settings(before, after,
                                              {"main", "dept-x"}, successors)
        self.assertTrue(ok, why)
        ok2, _ = self.module._prove_settings(before, widened, {"main", "dept-x"}, successors)
        self.assertFalse(ok2)

    def test_z11_4_capture_distinguishes_missing_empty_and_disabled(self):
        cfg = cfg_with(root_a2a={"enabled": False, "allow": []})
        self._ceo_entry(cfg, subagents={"allowAgents": []}, model="client-choice")
        cfg["agents"]["entries"]["dept-x"] = {
            "name": "dept-x", "tools": {"deny": ["exec"]},
            "subagents": {"model": "head-choice"}}
        rows = self.module._delegation_capture(cfg)
        self.assertEqual(rows["main"]["allowAgents"], [])
        self.assertEqual(rows["main"]["model"], "client-choice")
        self.assertEqual(rows["dept-x"]["allowAgents"], "missing")
        self.assertEqual(rows["dept-x"]["subagent_keys"], ["model"])
        self.assertEqual(rows["dept-x"]["tools_deny"], ["exec"])

    def test_z11_4_rollback_puts_the_original_ids_back(self):
        row = {"delegation_retargeted": [
            {"agent": "main", "path": "tools.agentToAgent.allow",
             "before": ["dept-old"], "after": ["dept-head"]},
            {"agent": "main", "path": "subagents.allowAgents",
             "before": ["dept-old"], "after": ["dept-head"]}]}
        cfg = cfg_with(root_a2a={"enabled": True, "allow": ["dept-head"]})
        self._ceo_entry(cfg, subagents={"allowAgents": ["dept-head"]})
        self.module._restore_delegation_refs(cfg, row)
        self.assertEqual(cfg["tools"]["agentToAgent"]["allow"], ["dept-old"])
        self.assertEqual(cfg["agents"]["entries"]["main"]["subagents"]["allowAgents"],
                         ["dept-old"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
