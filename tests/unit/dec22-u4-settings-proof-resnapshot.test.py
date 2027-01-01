#!/usr/bin/env python3
"""U4 (Dec 22): settings proof tolerates updater-owned fields and re-bases them.

    python3 -I tests/unit/dec22-u4-settings-proof-resnapshot.test.py

Live evidence (fleet-roll-20261222T111943Z-bfr): settings_proof_failure
"settings changed an agent outside the plan" fired on standard agents the
UPDATER changed between the frozen before-copy and a later --apply:
  dept-rescue-rangers on one box (memory.search.enabled=false in the
  frozen copy, absent live), dept-podcast on another (name "Podcast"
  -> "Podcast Specialist (Creative & Media)" + memory.search.enabled=false).

Cases:
  memory   the updater embeddings-guard delta (enabled dropped, extraPaths
           grown, multimodal/fallback normalised) is memory-only touched and
           passes _prove_settings; a model/subagents/workspace/extra-field
           change on the same agent still fails "outside the plan".
  kept     the kept three's package rename ("Podcast" -> KEPT_LABELS value)
           is allowed; "Boss Lady" still fails; a non-kept agent's rename
           still fails.
  rebase   _rebase_unowned copies the updater-owned fields (memory.search.*
           and the kept name) from live into the frozen copy and records
           before_rebased_utc; a client-touched field stays frozen and still
           fails the proof; a full run whose frozen copy holds the updater
           delta ends consolidated instead of settings_proof_failure.
  message  the outside-the-plan failure names the differing field path(s).
"""
from __future__ import annotations

import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SCRIPTS = REPO / "23-ai-workforce-blueprint" / "scripts"
CONVERTER = SCRIPTS / "core-company-convert.py"

sys.path.insert(0, str(SCRIPTS))
from test_canary_convert_finish import STUB, CANONICAL_JOBS  # noqa: E402
from test_wfc_core09_convert import build_tree, write_json  # noqa: E402


def _load(name):
    spec = importlib.util.spec_from_file_location(name, CONVERTER)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _entries_cfg(entries):
    return {"agents": {"entries": entries}, "bindings": []}


class ProofTolerance(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = _load("u4_conv")

    # ── memory.search updater delta ──────────────────────────────────────
    def test_updater_enabled_removed_is_memory_only(self):
        before = _entries_cfg({"dept-rescue-rangers": {
            "name": "Rescue Rangers",
            "memory": {"search": {"enabled": False}}}})
        after = _entries_cfg({"dept-rescue-rangers": {"name": "Rescue Rangers"}})
        self.assertIn("dept-rescue-rangers", self.mod._memory_only_ids(before, after))
        ok, why = self.mod._prove_settings(before, after,
                                           self.mod._memory_only_ids(before, after))
        self.assertTrue(ok, why)

    def test_updater_enabled_added_or_extra_paths_grown_is_memory_only(self):
        before = _entries_cfg({"dept-x": {"name": "X",
                                          "memory": {"search": {"extraPaths": ["/a"]}}}})
        after = _entries_cfg({"dept-x": {"name": "X", "memory": {"search": {
            "enabled": False, "extraPaths": ["/a", "/b"],
            "multimodal": {"enabled": False, "modalities": []},
            "fallback": "openai"}}}})
        self.assertIn("dept-x", self.mod._memory_only_ids(before, after))
        ok, why = self.mod._prove_settings(before, after, {"dept-x"})
        self.assertTrue(ok, why)

    def test_memory_only_does_not_tolerate_extra_paths_removed(self):
        before = _entries_cfg({"dept-x": {"name": "X",
                                          "memory": {"search": {"extraPaths": ["/a", "/b"]}}}})
        after = _entries_cfg({"dept-x": {"name": "X",
                                         "memory": {"search": {"extraPaths": ["/a"]}}}})
        self.assertNotIn("dept-x", self.mod._memory_only_ids(before, after))
        ok, why = self.mod._prove_settings(before, after, set())
        self.assertFalse(ok)
        self.assertIn("dept-x", why)

    def test_memory_only_does_not_tolerate_provider_or_model_change(self):
        before = _entries_cfg({"dept-x": {"name": "X", "memory": {"search": {
            "provider": "ollama", "model": "embeddinggemma"}}}})
        after = _entries_cfg({"dept-x": {"name": "X", "memory": {"search": {
            "provider": "gemini", "model": "gemini-embedding-2"}}}})
        self.assertNotIn("dept-x", self.mod._memory_only_ids(before, after))
        ok, why = self.mod._prove_settings(before, after, set())
        self.assertFalse(ok)
        self.assertIn("dept-x", why)

    # ── non-memory fields must still fail ────────────────────────────────
    def test_client_field_change_still_fails(self):
        base = {"name": "X", "workspace": "/w", "model": {"primary": "p/a"},
                "subagents": {"allowAgents": ["*"]}}
        for label, mutate, path in (
                ("model", lambda e: e.__setitem__("model", {"primary": "p/b"}), "models"),
                ("subagents", lambda e: e["subagents"].__setitem__("allowAgents", ["dept-y"]),
                 "subagents.allowAgents"),
                ("tools", lambda e: e.__setitem__("tools", {"deny": ["exec"]}), "tools"),
                ("workspace", lambda e: e.__setitem__("workspace", "/elsewhere"), "workspace"),
                ("systemPrompt", lambda e: e.__setitem__("systemPrompt", "be evil"), "systemPrompt"),
                ("extra", lambda e: e.__setitem__("temperature", 0.9), "temperature")):
            with self.subTest(label):
                before = _entries_cfg({"dept-plain": json.loads(json.dumps(base))})
                after = _entries_cfg({"dept-plain": json.loads(json.dumps(base))})
                mutate(after["agents"]["entries"]["dept-plain"])
                self.assertNotIn("dept-plain", self.mod._memory_only_ids(before, after))
                ok, why = self.mod._prove_settings(before, after, set())
                self.assertFalse(ok, label)
                if label != "model":  # model change is its own message: "settings section changed: models"
                    self.assertIn("dept-plain", why)
                self.assertIn(path, why, why)  # differing path named

    def test_memory_delta_plus_client_field_change_still_fails(self):
        before = _entries_cfg({"dept-x": {"name": "X",
                                          "memory": {"search": {"enabled": False}}}})
        after = _entries_cfg({"dept-x": {"name": "X", "systemPrompt": "changed"}})
        self.assertNotIn("dept-x", self.mod._memory_only_ids(before, after))
        ok, why = self.mod._prove_settings(before, after, set())
        self.assertFalse(ok)
        self.assertIn("systemPrompt", why)

    # ── updater CEO tool gate on the router ──────────────────────────────
    def test_updater_ceo_gate_on_main_passes_and_any_other_change_fails(self):
        lib = (REPO / "hooks" / "lib-ceo-tool-gate.sh").read_text()
        def arr(name):
            body = lib.split("\n%s=(" % name, 1)[1]
            body = "\n".join(line.split("#")[0] for line in body.splitlines()).split(")", 1)[0]
            return re.findall(r'"([^"]+)"', body)
        self.assertEqual(list(self.mod._GATE_ALLOW), arr("CEO_GATE_ALLOW_TOOLS"))
        self.assertEqual(list(self.mod._GATE_PROVIDERS), arr("CEO_GATE_MCP_PROVIDERS"))
        gate = {"deny": [p + "__*" for p in self.mod._GATE_PROVIDERS],
                "allow": list(self.mod._GATE_ALLOW),
                "byProvider": {p: {"deny": ["*"]} for p in self.mod._GATE_PROVIDERS}}
        bare = {"name": "X", "workspace": "/w"}
        gated = dict(bare, subagents={"allowAgents": ["*"]}, tools=gate)
        def proof(aid, b, a):
            return self.mod._prove_settings(_entries_cfg({aid: b}), _entries_cfg({aid: a}), set())
        self.assertTrue(*proof("main", bare, gated))
        for label, aid, b, a in (
                ("not a router", "dept-plain", bare, gated),
                ("extra tool", "main", bare, dict(gated, tools=dict(gate, allow=gate["allow"] + ["browser"]))),
                ("gate missing a deny", "main", bare, dict(gated, tools=dict(gate, deny=[]))),
                ("narrow allowAgents", "main", bare, dict(gated, subagents={"allowAgents": ["y"]})),
                ("client tools replaced", "main", dict(bare, tools={"deny": ["exec"]}), gated),
                ("plus another field", "main", bare, dict(gated, workspace="/elsewhere"))):
            with self.subTest(label):
                self.assertFalse(proof(aid, b, a)[0])

    # ── kept three package rename ────────────────────────────────────────
    def test_kept_podcast_package_rename_is_allowed(self):
        before = _entries_cfg({"dept-podcast": {"name": "Podcast",
                                                "memory": {"search": {"enabled": False}}}})
        after = _entries_cfg({"dept-podcast": {
            "name": "Podcast Specialist (Creative & Media)"}})
        self.assertIn("dept-podcast", self.mod._memory_only_ids(before, after))
        ok, why = self.mod._prove_settings(before, after, {"dept-podcast"})
        self.assertTrue(ok, why)

    def test_kept_rename_to_client_name_still_fails(self):
        before = _entries_cfg({"dept-podcast": {"name": "Podcast"}})
        after = _entries_cfg({"dept-podcast": {"name": "Boss Lady"}})
        self.assertNotIn("dept-podcast", self.mod._memory_only_ids(before, after))
        ok, why = self.mod._prove_settings(before, after, set())
        self.assertFalse(ok)
        self.assertIn("dept-podcast", why)
        self.assertIn("name", why)

    def test_non_kept_rename_still_fails(self):
        before = _entries_cfg({"dept-rescue-rangers": {"name": "Rescue Rangers"}})
        after = _entries_cfg({"dept-rescue-rangers": {"name": "Boss Lady"}})
        self.assertNotIn("dept-rescue-rangers", self.mod._memory_only_ids(before, after))
        ok, why = self.mod._prove_settings(before, after, set())
        self.assertFalse(ok)
        self.assertIn("dept-rescue-rangers", why)

    def test_kept_rename_plus_client_field_still_fails(self):
        before = _entries_cfg({"dept-podcast": {"name": "Podcast", "model": {"primary": "p/a"}}})
        after = _entries_cfg({"dept-podcast": {
            "name": "Podcast Specialist (Creative & Media)", "model": {"primary": "p/b"}}})
        self.assertNotIn("dept-podcast", self.mod._memory_only_ids(before, after))
        ok, why = self.mod._prove_settings(before, after, set())
        self.assertFalse(ok)


class RebaseUnowned(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = _load("u4_conv_rebase")

    def _box(self, tmp, frozen, live, receipt=None, before=None):
        tmp = Path(tmp)
        cfg = tmp / "openclaw.json"
        cfg.write_text(json.dumps(live))
        bc = tmp / "before.json"
        bc.write_text(json.dumps(frozen))
        box = type("B", (), {"config": cfg})()
        rc = receipt if receipt is not None else {}
        self.mod._rebase_unowned(box, bc, rc)
        return json.loads(bc.read_text()), rc, bc

    def test_rebase_takes_updater_fields_from_live_and_stamps_receipt(self):
        frozen = {"agents": {"entries": {
            "dept-rescue-rangers": {"name": "Rescue Rangers",
                                    "memory": {"search": {"enabled": False, "extraPaths": ["/a"]}}},
            "dept-podcast": {"name": "Podcast", "model": "keep-me"}}},
            "models": {"m": 1}}
        live = {"agents": {"entries": {
            "dept-rescue-rangers": {"name": "Rescue Rangers",
                                    "memory": {"search": {"extraPaths": ["/a", "/b"]}}},
            "dept-podcast": {"name": "Podcast Specialist (Creative & Media)",
                             "model": "new-model"}}},
            "models": {"m": 2}}
        with tempfile.TemporaryDirectory() as td:
            rebased, rc, bc = self._box(td, frozen, live)
        ent = rebased["agents"]["entries"]
        # updater memory delta: enabled gone, extraPaths grown, no stale key
        self.assertNotIn("enabled", ent["dept-rescue-rangers"]["memory"]["search"])
        self.assertEqual(ent["dept-rescue-rangers"]["memory"]["search"]["extraPaths"], ["/a", "/b"])
        # kept package name from live; model rebase already existed
        self.assertEqual(ent["dept-podcast"]["name"], "Podcast Specialist (Creative & Media)")
        self.assertEqual(ent["dept-podcast"]["model"], "new-model")
        self.assertTrue(rc.get("before_rebased_utc"))
        ok, why = self.mod._prove_settings(rebased, live, {"dept-rescue-rangers", "dept-podcast"})
        self.assertTrue(ok, why)

    def test_rebase_leaves_client_touched_fields_frozen(self):
        frozen = {"agents": {"entries": {
            "dept-x": {"name": "X", "systemPrompt": "old", "memory": {"search": {"enabled": False}}}}}}
        live = {"agents": {"entries": {
            "dept-x": {"name": "X", "systemPrompt": "CLIENT EDIT", "memory": {"search": {}}}}}}
        with tempfile.TemporaryDirectory() as td:
            rebased, rc, bc = self._box(td, frozen, live)
        self.assertEqual(rebased["agents"]["entries"]["dept-x"]["systemPrompt"], "old")
        ok, why = self.mod._prove_settings(rebased, live, set())
        self.assertFalse(ok)
        self.assertIn("dept-x", why)
        self.assertIn("systemPrompt", why)

    def test_rebase_ignores_non_kept_name_and_non_updater_memory_keys(self):
        frozen = {"agents": {"entries": {
            "dept-plain": {"name": "Plain", "memory": {"search": {"provider": "ollama"}}}}}}
        live = {"agents": {"entries": {
            "dept-plain": {"name": "Boss Lady", "memory": {"search": {"provider": "gemini"}}}}}}
        with tempfile.TemporaryDirectory() as td:
            rebased, rc, bc = self._box(td, frozen, live)
        self.assertEqual(rebased["agents"]["entries"]["dept-plain"]["name"], "Plain")
        self.assertEqual(rebased["agents"]["entries"]["dept-plain"]["memory"]["search"]["provider"], "ollama")


class FullRunFixture(unittest.TestCase):
    """A real convert run whose frozen before-copy holds what the updater did."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="u4-proof-"))
        cls.stub = cls.tmp / "bin"
        cls.stub.mkdir()
        cls.base = build_tree(cls.tmp / "base" / ".openclaw", cls.stub)
        exe = cls.stub / "openclaw"
        exe.write_text(STUB % {"python": sys.executable}, encoding="utf-8")
        exe.chmod(0o755)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def fresh(self, name):
        write_json(self.stub / "jobs.json", CANONICAL_JOBS)
        dst = self.tmp / name / ".openclaw"
        shutil.copytree(self.base, dst)
        from test_core_ceo_routing import make_cc_db  # lazy: routing imports build_tree from core09
        make_cc_db(dst)  # the board a real box carries (prove 5/9)
        return dst

    def run_conv(self, root, phase="convert"):
        env = dict(os.environ)
        env["HOME"] = str(Path(root).parent)
        env["PATH"] = str(self.stub) + os.pathsep + env.get("PATH", "")
        env["STUB_BOX"] = str(root)
        env["STUB_JOBS"] = str(self.stub / "jobs.json")
        for key in ("STUB_DELETE_SLEEP", "STUB_MUTATE_MEMORY", "STUB_NO_DELETE"):
            env.pop(key, None)
        return subprocess.run(
            [sys.executable, "-I", str(CONVERTER), "--root", str(root),
             "--apply", "--phase", phase],
            capture_output=True, text=True, timeout=600, env=env)

    def receipt(self, root):
        return json.loads((Path(root) / "workspace"
                           / ".core-company-convert.receipt.json").read_text())

    def seed_foldable(self, root):
        ids = []
        cfg = json.loads((Path(root) / "openclaw.json").read_text())
        # dept-graphics shaped too: every real agent has a folder (prove 3).
        skip = ("dept-rescue-rangers", "dept-presentations",
                "dept-podcast", "dept-master-orchestrator")
        for aid in cfg["agents"]["entries"]:
            if aid.startswith("dept-") and aid not in skip:
                folder = Path(root) / "agents" / aid
                (folder / "agent").mkdir(parents=True, exist_ok=True)
                (folder / "agent" / "openclaw-agent.sqlite").write_text("db-%s\n" % aid)
                (folder / "sessions").mkdir(parents=True, exist_ok=True)
                (folder / "sessions" / "sessions.jsonl").write_text("sess-%s\n" % aid)
                (folder / "MEMORY.md").write_text("mem-%s\n" % aid)
                ids.append(aid)
        return ids

    def test_full_run_tolerates_updater_delta_in_frozen_before_copy(self):
        """Updater-delta shape: the frozen copy has the updater's delta; a
        full-run --apply that reaches the settings proof ends consolidated,
        not settings_proof_failure."""
        root = self.fresh("updaterdelta")
        self.seed_foldable(root)
        proc = self.run_conv(root)
        self.assertEqual(proc.returncode, 0, proc.stdout[-3000:] + proc.stderr[-1000:])
        self.assertIn("STATUS=consolidated", proc.stdout)
        before_copy = Path(root) / "workspace" / ".core-company-convert.receipt.config.before.json"
        frozen = json.loads(before_copy.read_text())
        # the updater's embeddings guard / gateway normalisation: rangers had
        # memory.search.enabled=false in the frozen copy, the kept names were old
        frozen["agents"]["entries"].setdefault("dept-rescue-rangers", {})
        frozen["agents"]["entries"]["dept-rescue-rangers"]["memory"] = {"search": {"enabled": False}}
        frozen["agents"]["entries"]["dept-podcast"]["name"] = "Podcast"
        before_copy.write_text(json.dumps(frozen, indent=2) + "\n")
        rc = self.receipt(root)
        rc["config_sha256_before"] = __import__("hashlib").sha256(before_copy.read_bytes()).hexdigest()
        rc["completed"] = False
        rc.pop("finished_phase", None)
        rc.pop("verified_finish_utc", None)
        (Path(root) / "workspace" / ".core-company-convert.receipt.json").write_text(
            json.dumps(rc, indent=2, sort_keys=True) + "\n")
        # Force the full _do_convert path (the box is not consolidated_now):
        # the plan/proof runs at all, like a retire-pending box the updater
        # changed.
        st_path = Path(root) / "workspace" / ".workforce-build-state.json"
        st = json.loads(st_path.read_text())
        st["coreCompanyPhase"] = "retiring"
        st_path.write_text(json.dumps(st, indent=2) + "\n")
        proc2 = self.run_conv(root)
        self.assertEqual(proc2.returncode, 0, proc2.stdout[-3000:] + proc2.stderr[-1000:])
        rc2 = self.receipt(root)
        self.assertNotIn("settings_proof_failure", rc2, rc2.get("settings_proof_failure"))
        self.assertIn("STATUS=consolidated", proc2.stdout)
        # a real client edit to a non-updater field still fails the same path
        root2 = self.fresh("clientedit")
        self.seed_foldable(root2)
        self.assertEqual(self.run_conv(root2).returncode, 0)
        cfg_path = Path(root2) / "openclaw.json"
        cfg = json.loads(cfg_path.read_text())
        cfg["agents"]["entries"]["dept-rescue-rangers"]["systemPrompt"] = "CLIENT EDIT"
        cfg_path.write_text(json.dumps(cfg, indent=2) + "\n")
        st2 = json.loads((Path(root2) / "workspace" / ".workforce-build-state.json").read_text())
        st2["coreCompanyPhase"] = "retiring"
        (Path(root2) / "workspace" / ".workforce-build-state.json").write_text(json.dumps(st2, indent=2) + "\n")
        rc0 = self.receipt(root2)
        rc0["completed"] = False
        rc0.pop("finished_phase", None)
        rc0.pop("verified_finish_utc", None)
        (Path(root2) / "workspace" / ".core-company-convert.receipt.json").write_text(
            json.dumps(rc0, indent=2, sort_keys=True) + "\n")
        proc3 = self.run_conv(root2)
        rc3 = self.receipt(root2)
        self.assertIn("settings changed an agent outside the plan: dept-rescue-rangers (systemPrompt)",
                      rc3.get("settings_proof_failure", ""), proc3.stdout[-2000:])


if __name__ == "__main__":
    unittest.main(verbosity=2)
