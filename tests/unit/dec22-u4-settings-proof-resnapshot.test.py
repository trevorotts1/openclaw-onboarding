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

    # ── kept custom head: gateway-materialized per-agent models catalog ──
    def test_custom_head_models_catalog_additive_is_allowed(self):
        before = _entries_cfg({"dept-fixture-custom": {
            "name": "Custom A", "workspace": "/w",
            "models": {"vendor/m1": {"params": {"thinking": {"type": "enabled"}}}}}})
        after = _entries_cfg({"dept-fixture-custom": {
            "name": "Custom A", "workspace": "/w",
            "models": {"vendor/m1": {"params": {"thinking": {"type": "enabled"}, "temperature": 0.2}},
                       "vendor/m2": {"alias": "two"}}}})
        ok, why = self.mod._prove_settings(before, after, set(),
                                           custom_heads={"dept-fixture-custom"})
        self.assertTrue(ok, why)

    def test_custom_head_models_missing_block_added_is_allowed(self):
        before = _entries_cfg({"dept-fixture-custom": {"name": "Custom A", "workspace": "/w"}})
        after = _entries_cfg({"dept-fixture-custom": {
            "name": "Custom A", "workspace": "/w",
            "models": {"vendor/m1": {"params": {"thinking": {"type": "enabled"}}}}}})
        ok, why = self.mod._prove_settings(before, after, set(),
                                           custom_heads={"dept-fixture-custom"})
        self.assertTrue(ok, why)

    def test_custom_head_models_tolerance_is_custom_heads_only(self):
        before = _entries_cfg({"dept-fixture-standard": {"name": "Standard", "workspace": "/w"}})
        after = _entries_cfg({"dept-fixture-standard": {
            "name": "Standard", "workspace": "/w",
            "models": {"vendor/m1": {"params": {}}}}})
        for heads in (None, set(), {"dept-fixture-custom"}):
            with self.subTest(heads=heads):
                ok, why = self.mod._prove_settings(before, after, set(), custom_heads=heads)
                self.assertFalse(ok)
                self.assertIn("dept-fixture-standard", why)

    def test_custom_head_models_tolerance_rejects_edits(self):
        base = {"name": "Custom A", "workspace": "/w",
                "models": {"vendor/m1": {"params": {"thinking": {"type": "enabled"}}}}}
        cases = (
            ("changed catalog value",
             lambda e: e["models"]["vendor/m1"]["params"]["thinking"].__setitem__("type", "disabled")),
            ("removed catalog key", lambda e: e["models"].pop("vendor/m1")),
            ("changed model", lambda e: e.__setitem__("model", {"primary": "p/b"})),
            ("changed modelPolicy", lambda e: e.__setitem__("modelPolicy", {"allow": ["p/b"]})),
            ("added subagents", lambda e: e.__setitem__("subagents", {"allowAgents": ["*"]})),
            ("added tools", lambda e: e.__setitem__("tools", {"deny": ["exec"]})),
            ("changed workspace", lambda e: e.__setitem__("workspace", "/elsewhere")),
            ("models plus another field",
             lambda e: (e["models"].__setitem__("vendor/m2", {"params": {}}),
                        e.__setitem__("workspace", "/elsewhere"))),
        )
        for label, mutate in cases:
            with self.subTest(label):
                before = _entries_cfg({"dept-fixture-custom": json.loads(json.dumps(base))})
                after = _entries_cfg({"dept-fixture-custom": json.loads(json.dumps(base))})
                mutate(after["agents"]["entries"]["dept-fixture-custom"])
                ok, why = self.mod._prove_settings(before, after, set(),
                                                   custom_heads={"dept-fixture-custom"})
                self.assertFalse(ok, label)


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

    def test_rebase_takes_live_model_policy_allow_list_only(self):
        frozen = {"agents": {"entries": {
            "remote-a": {"name": "A", "modelPolicy": {"allow": ["m1", "m2"], "provider": "keep"}},
            "dept-b": {"name": "B", "modelPolicy": {"allow": ["m1"]}}}}}
        live = {"agents": {"entries": {
            "remote-a": {"name": "A", "modelPolicy": {"allow": ["m1", "m2", "m3"], "provider": "live-only"}},
            "dept-b": {"name": "B", "modelPolicy": {"allow": ["m1", "m2", "m3"]}}}}}
        with tempfile.TemporaryDirectory() as td:
            rebased, rc, bc = self._box(td, frozen, live)
        ent = rebased["agents"]["entries"]
        self.assertEqual(ent["remote-a"]["modelPolicy"]["allow"], ["m1", "m2", "m3"])
        self.assertEqual(ent["dept-b"]["modelPolicy"]["allow"], ["m1", "m2", "m3"])
        # only allow is rebased: another modelPolicy key stays frozen and fails
        self.assertEqual(ent["remote-a"]["modelPolicy"]["provider"], "keep")
        ok, why = self.mod._prove_settings(rebased, live, {"remote-a", "dept-b"})
        self.assertTrue(ok, why)
        ok, why = self.mod._prove_settings(rebased, live, set())
        self.assertFalse(ok)
        self.assertIn("remote-a", why)
        self.assertIn("modelPolicy.provider", why)

    def test_modelpolicy_change_without_rebase_still_fails(self):
        before = _entries_cfg({"remote-a": {"name": "A", "modelPolicy": {"allow": ["m1"]}}})
        after = _entries_cfg({"remote-a": {"name": "A", "modelPolicy": {"allow": ["m1", "m2"]}}})
        ok, why = self.mod._prove_settings(before, after, set())
        self.assertFalse(ok)
        self.assertIn("remote-a", why)
        self.assertIn("modelPolicy.allow", why)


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

    def test_full_run_rebases_refreshed_modelpolicy_allow_from_live(self):
        """Filed Dec 31: the roll refreshed every agent's modelPolicy.allow
        between the frozen before-copy and this run; the settings proof flagged
        an untouched agent (modelPolicy.allow outside the plan). The rebase
        takes the live allow list, so the full run ends consolidated."""
        root = self.fresh("modelpolicy")
        self.seed_foldable(root)
        cfg_path = Path(root) / "openclaw.json"
        cfg = json.loads(cfg_path.read_text())
        for ent in cfg["agents"]["entries"].values():
            if isinstance(ent, dict):
                ent["modelPolicy"] = {"allow": ["m1", "m2"]}
        cfg_path.write_text(json.dumps(cfg, indent=2) + "\n")
        proc = self.run_conv(root)
        self.assertEqual(proc.returncode, 0, proc.stdout[-3000:] + proc.stderr[-1000:])
        self.assertIn("STATUS=consolidated", proc.stdout)
        # the roll refreshes the shared allow list on every existing agent
        cfg = json.loads(cfg_path.read_text())
        for ent in cfg["agents"]["entries"].values():
            if isinstance(ent, dict) and isinstance(ent.get("modelPolicy"), dict):
                ent["modelPolicy"]["allow"] = ["m1", "m2", "m3", "m4"]
        cfg_path.write_text(json.dumps(cfg, indent=2) + "\n")
        # force the full _do_convert path (receipt not finished, phase retiring)
        st_path = Path(root) / "workspace" / ".workforce-build-state.json"
        st = json.loads(st_path.read_text())
        st["coreCompanyPhase"] = "retiring"
        st_path.write_text(json.dumps(st, indent=2) + "\n")
        rc = self.receipt(root)
        rc["completed"] = False
        rc.pop("finished_phase", None)
        rc.pop("verified_finish_utc", None)
        (Path(root) / "workspace" / ".core-company-convert.receipt.json").write_text(
            json.dumps(rc, indent=2, sort_keys=True) + "\n")
        proc2 = self.run_conv(root)
        self.assertEqual(proc2.returncode, 0, proc2.stdout[-3000:] + proc2.stderr[-1000:])
        rc2 = self.receipt(root)
        self.assertNotIn("settings_proof_failure", rc2, rc2.get("settings_proof_failure"))
        self.assertIn("STATUS=consolidated", proc2.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
