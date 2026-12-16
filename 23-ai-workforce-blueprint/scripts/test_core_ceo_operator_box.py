#!/usr/bin/env python3
"""Six defects found when the consolidation repair first ran on the operator box.

    python3 -I test_core_ceo_operator_box.py

Each fixture has the operator box's real shape: Telegram route bindings for a
rescue bot and a local-model bot AHEAD of main's wildcard binding, a second agent
(trevors-voice) on main's workspace, a custom team head folder, and a Command
Center whose env file is not beside its board. Each fails on the first build of
the repair (PR 4628, bb2f15c79) and passes now.
"""
import importlib.util
import json
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent


def _load(name, filename):
    spec = importlib.util.spec_from_file_location(name, str(HERE / filename))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


roster = _load("ob_roster", "core_roster.py")
repair = _load("ob_repair", "core_ceo_repair.py")
conv = _load("ob_conv", "core-company-convert.py")
CEO_NAME = "CEO / Master Orchestrator"


def operator_cfg(shared_ws="/ws/clawd"):
    return {
        "agents": {"ownership": "explicit", "entries": {
            "main": {"name": CEO_NAME, "workspace": shared_ws},
            "trevors-voice": {"name": "Trevor's Voice", "workspace": shared_ws},
            "rescue-rangers": {"name": "Rescue Rangers", "workspace": "/ws/rr"},
            "ollama-local": {"name": "Ollama Local", "workspace": "/ws/ol"},
        }},
        "bindings": [
            {"type": "route", "agentId": "rescue-rangers", "match": {"channel": "telegram", "accountId": "rescue-rangers"}},
            {"type": "route", "agentId": "ollama-local", "match": {"channel": "telegram", "accountId": "operator"}},
            {"agentId": "main", "match": {"channel": "slack", "accountId": "*"}},
            {"agentId": "main", "match": {"channel": "telegram", "accountId": "*"}},
        ],
    }


def stub_openclaw(directory, body):
    exe = Path(directory) / "openclaw"
    exe.write_text("#!%s\n%s\n" % (sys.executable, body))
    exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    return exe


class PathStub:
    """Puts a fake ``openclaw`` first on PATH for one test."""
    def __init__(self, body):
        self.dir, self.body = tempfile.TemporaryDirectory(), body

    def __enter__(self):
        stub_openclaw(self.dir.name, self.body)
        self.old = os.environ["PATH"]
        os.environ["PATH"] = self.dir.name + os.pathsep + self.old
        return self

    def __exit__(self, *exc):
        os.environ["PATH"] = self.old
        self.dir.cleanup()


class OperatorBox(unittest.TestCase):
    # (1) the CEO is main, never a side-channel bot; the config stays valid
    def test_1_route_bindings_never_pick_the_ceo_or_rename_main(self):
        cfg = operator_cfg()
        self.assertEqual(roster.resolve_ceo_id(cfg), "main")
        before = json.loads(json.dumps(cfg))
        repair.repair_cfg(cfg, {})
        entries = cfg["agents"]["entries"]
        self.assertEqual(entries["main"]["name"], CEO_NAME)
        self.assertFalse([k for k, v in entries.items() if "default" in v])
        self.assertEqual(entries["rescue-rangers"], before["agents"]["entries"]["rescue-rangers"])

    def test_1_owner_rebind_ignores_route_bindings(self):
        cfg = operator_cfg()
        del cfg["bindings"][2]                                  # no slack binding to main
        cfg["bindings"][2]["agentId"] = "dept-creative-media"   # a folded head holds the wildcard
        repair.repair_cfg(cfg, {})
        self.assertEqual([b["agentId"] for b in cfg["bindings"][:2]], ["rescue-rangers", "ollama-local"])
        self.assertEqual(cfg["bindings"][2]["agentId"], "main")

    def test_1_a_repair_the_validator_rejects_is_refused_and_never_written(self):
        validator = ("import json,os,sys\n"
                     "t=open(os.environ['OPENCLAW_CONFIG_PATH']).read()\n"
                     "bad='\"default\": true' in t\n"
                     "print(json.dumps({'valid': not bad, 'issues': [{'path':'agents.entries','message':'default markers need owners'}] if bad else []}))\n")
        with PathStub(validator), tempfile.TemporaryDirectory() as tmp:
            box = SimpleNamespace(root=Path(tmp))
            good, bad = operator_cfg(), operator_cfg()
            bad["agents"]["entries"]["rescue-rangers"]["default"] = True
            self.assertEqual(conv._config_still_valid(box, good, json.loads(json.dumps(good))), (True, ""))
            ok, why = conv._config_still_valid(box, good, bad)
            self.assertFalse(ok)
            self.assertIn("default markers need owners", why)
            self.assertEqual(os.listdir(tmp), [])   # the private copy is gone

    # (2) the CEO's routing text names the consolidated heads
    def test_2_routing_table_names_heads_not_retired_departments(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp) / "clawd"
            ws.mkdir()
            (ws / "AGENTS.md").write_text(
                "intro `graphics` stays here\n" + repair.ROUTE_BEGIN + "\n| When | Route to department |\n|---|---|\n"
                '| "match this brand style" | `graphics` |\n| "run my social" | `social-media` |\n'
                '| "build a workflow" | `crm` |\n' + repair.ROUTE_END + "\n")
            cfg = operator_cfg(str(ws))
            self.assertEqual(sorted(repair.routing_text(cfg, dry=True)), ["crm", "graphics", "social-media"])
            self.assertIn("`graphics` |", (ws / "AGENTS.md").read_text())   # dry run wrote nothing
            repair.routing_text(cfg)
            text = (ws / "AGENTS.md").read_text()
            self.assertIn("| `Creative & Media` (graphics) |", text)
            self.assertIn("| `Marketing & Growth` (social-media) |", text)
            self.assertIn("| `Technology & Automation` (crm) |", text)
            self.assertIn("intro `graphics` stays here", text)
            self.assertEqual(repair.routing_text(cfg), [])   # second run changes nothing

    # (3) the retired-folder catch-up reads the gateway list, or falls back to the config
    def test_3_gateway_list_with_a_notice_before_the_json_is_read(self):
        body = ("print('[plugins] webhooks removed')\n"
                "import json;print(json.dumps([{'id':'main'},{'id':'dept-x'}]))\n")
        with PathStub(body):
            self.assertEqual(sorted(conv._gateway_agents()), ["dept-x", "main"])

    def test_3_unreadable_gateway_list_falls_back_to_the_config(self):
        cfg = operator_cfg()
        box = SimpleNamespace(maybe_cfg=lambda: cfg, root=Path("/nonexistent"))
        keep = (conv._folder_lease_live, conv._active_recently)
        conv._folder_lease_live = lambda box, aid: False
        conv._active_recently = lambda ids: (set(), False)
        try:
            with PathStub("import sys\nsys.exit(1)\n"):
                ok, why = conv._archive_precondition(box, "dept-gone")
                self.assertNotIn("unreadable", why)
                self.assertTrue(ok, why)
                self.assertFalse(conv._archive_precondition(box, "main")[0])   # still on the roster
        finally:
            conv._folder_lease_live, conv._active_recently = keep

    # (4) the Command Center's env is found where the app runs; none is not a failure
    def test_4_cc_env_is_found_beside_the_app_not_the_board(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            (home / "data").mkdir()
            (home / "projects" / "mission-control").mkdir(parents=True)
            (home / "projects" / "mission-control" / ".env.local").write_text("A=1\n")
            old = {k: os.environ.get(k) for k in ("HOME", "CC_APP_DIR")}
            os.environ["HOME"] = tmp
            os.environ.pop("CC_APP_DIR", None)
            try:
                self.assertEqual(repair.cc_app_dir(home / "data" / "mission-control.db"),
                                 home / "projects" / "mission-control")
                (home / "projects" / "mission-control" / ".env.local").unlink()
                self.assertIsNone(repair.cc_app_dir(home / "data" / "mission-control.db"))
                rc, why = repair.persona_context(home / "data" / "mission-control.db")
                self.assertEqual(rc, 0, why)
                self.assertIn("not applicable", why)
            finally:
                for k, v in old.items():
                    os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)

    # (5) a workspace two agents share is never unlinked, never drifted
    def test_5_shared_workspace_keeps_the_canonical_files_in_both_modes(self):
        for mode in ("accept", "reject"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as tmp:
                ws, other = Path(tmp) / "clawd", Path(tmp) / "rr"
                ws.mkdir()
                for n in repair.SHARED:
                    (ws / n).write_text("canonical %s\n" % n)
                cfg = operator_cfg(str(ws))
                # the second agent spells the same folder differently
                cfg["agents"]["entries"]["trevors-voice"]["workspace"] = str(ws) + "/../clawd"
                cfg["agents"]["entries"]["rescue-rangers"]["workspace"] = str(other)
                cfg["agents"]["entries"]["ollama-local"]["workspace"] = str(other) + "-ol"
                keep = repair.CEO_WS
                repair.CEO_WS = lambda: ws
                os.environ["OC_REPAIR_LINK_GUARD"] = mode
                try:
                    repair.unify_shared(tmp, cfg, {})
                    for n in repair.SHARED:
                        self.assertTrue((ws / n).is_file() and not (ws / n).is_symlink(), n)
                        self.assertEqual((ws / n).read_text(), "canonical %s\n" % n)
                        self.assertEqual((other / n).read_text(), "canonical %s\n" % n)
                    self.assertEqual(repair.shared_drift(tmp, cfg, {}), [])
                finally:
                    repair.CEO_WS = keep
                    os.environ.pop("OC_REPAIR_LINK_GUARD", None)

    # (6) a client's own team head is counted apart from the eleven
    def test_6_custom_team_head_is_not_a_twelfth_head(self):
        table = roster.department_table()
        entries = {"main": {}, "dept-black-woman-ink": {"workspace": "/x/black-woman-ink", "createdBy": "client"}}
        for d in table["departments"].values():
            entries[d["agent"]] = {"workspace": "/x/" + d["agent"]}
        state = {"company": {"agentNames": {}}, "departments": [],
                 "canonicalReconciliation": {"decisions": {}, "customDepartments": [{"name": "Black Woman Ink"}]}}
        plan = roster.roster(state, config={"agents": {"entries": entries}}, jobs=[])
        core, custom = conv.head_counts(entries, plan)
        self.assertEqual(core, 11)
        self.assertEqual(custom, ["dept-black-woman-ink"])


if __name__ == "__main__":
    unittest.main()
