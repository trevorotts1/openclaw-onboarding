#!/usr/bin/env python3
"""Fable fix D (D1-D4): retired stays retired, kept stays kept, only the
client's own words make a custom department.

  D1  state['departments'] / clientCustoms rows are machine lists, never the
      client's voice: unshipped names go to unknown_departments, never to a
      custom head. Only customDepartments / customKeeps declare a custom.
      build-workforce writes offFloorSelections (clientCustoms alias kept).
  D2  a fold records state['convertRetired']; _removed_departments returns it;
      --check suppresses its department; rollback removes it.
  D3  keptAgents holds {id, reason, by, utc}; _client_owned_ids returns them;
      --keep / --unkeep; --rollback --only writes one.
  D4  convertRetired never removes a standard head.

Run: python3 -I -B test_fable_d_retire_kept.py
"""
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from test_wfc_core09_convert import build_tree, write_json  # noqa: E402

CONVERTER = HERE / "core-company-convert.py"
ROSTER = HERE / "core_roster.py"


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


roster_mod = _load("core_roster_d", ROSTER)


class D1CustomRule(unittest.TestCase):
    def test_d1_machine_row_never_makes_a_custom_head(self):
        state = {"departments": [{"id": "general-purpose-1"}]}
        out = roster_mod.roster(state, config={"agents": {"entries": {}}}, jobs=[])
        self.assertEqual(out["custom_heads"], [],
                         "a state.departments row became a custom head")
        self.assertIn("general-purpose-1", out["unknown_departments"])

    def test_d1_declared_custom_still_is_a_custom_head(self):
        state = {"customDepartments": [{"name": "Alumni Community"}]}
        out = roster_mod.roster(state, config={"agents": {"entries": {}}}, jobs=[])
        self.assertIn("alumni-community", [h["department"] for h in out["custom_heads"]])

    def test_d1_client_customs_is_machine_list_too(self):
        state = {"canonicalReconciliation": {"clientCustoms": ["ghl-convert-flow"]}}
        out = roster_mod.roster(state, config={"agents": {"entries": {}}}, jobs=[])
        self.assertEqual(out["custom_heads"], [])
        self.assertIn("ghl-convert-flow", out["unknown_departments"])

    def test_d1_off_floor_selections_is_read_same_as_client_customs(self):
        for key in ("clientCustoms", "offFloorSelections"):
            state = {"canonicalReconciliation": {key: ["general-purpose-2"]}}
            out = roster_mod.roster(state, config={"agents": {"entries": {}}}, jobs=[])
            self.assertEqual(out["custom_heads"], [])
            self.assertIn("general-purpose-2", out["unknown_departments"])

    def test_d1_writer_renames_key_and_keeps_alias(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        state_path = Path(tmp.name) / "state.json"
        state_path.write_text(json.dumps({}))
        bw = _load("build_workforce_d1_w", HERE / "build-workforce.py")
        saved = bw._build_state_path
        bw._build_state_path = lambda: str(state_path)
        try:
            bw._write_canonical_reconciliation({
                "autoIncluded": [], "offFloorSelections": ["general-purpose-1"],
                "floorSize": 29, "decisions": {}, "source": "test"})
        finally:
            bw._build_state_path = saved
        rec = json.loads(state_path.read_text())["canonicalReconciliation"]
        self.assertEqual(rec.get("offFloorSelections"), ["general-purpose-1"])
        self.assertEqual(rec.get("clientCustoms"), ["general-purpose-1"],
                         "clientCustoms alias kept for one release")


class D4StandardHeadNotRemovedByConvertRetired(unittest.TestCase):
    def test_d4_convert_retired_never_removes_a_standard_head(self):
        state = {"convertRetired": [{"id": "dept-sales-partnerships", "slug": "sales-partnerships"}]}
        out = roster_mod.roster(state, config={"agents": {"entries": {}}}, jobs=[])
        self.assertIn("sales-partnerships", [h["department"] for h in out["heads"]])

    def test_d4_owner_removal_still_removes_the_head(self):
        state = {"removedDepartments": ["sales-partnerships"]}
        out = roster_mod.roster(state, config={"agents": {"entries": {}}}, jobs=[])
        self.assertNotIn("sales-partnerships", [h["department"] for h in out["heads"]])

    def test_d2_convert_retired_still_suppresses_a_custom_head(self):
        state = {"customDepartments": [{"slug": "alumni-community", "name": "Alumni"}],
                 "convertRetired": [{"id": "dept-alumni-community", "slug": "alumni-community"}]}
        out = roster_mod.roster(state, config={"agents": {"entries": {}}}, jobs=[])
        self.assertNotIn("alumni-community", [h["department"] for h in out["custom_heads"]])


class D3KeptAgents(unittest.TestCase):
    def test_kept_agents_row_returns_owned_with_reason(self):
        state = {"keptAgents": [{"id": "andrea", "reason": "person line",
                                 "by": "operator", "utc": "2026-12-21T00:00:00Z"}]}
        entries = {"main": {}, "andrea": {"workspace": "/x/andrea"}}
        out = roster_mod.roster(state, config={"agents": {"entries": entries}}, jobs=[])
        self.assertIn("andrea", out["client_owned"])
        self.assertNotIn("andrea", out["retire_allow_list"])
        head = next(h for h in out["custom_heads"] if h["id"] == "andrea")
        self.assertEqual(head["kept_reason"], "recorded keep: person line")

    def test_without_row_an_unknown_bare_id_is_not_folded(self):
        entries = {"main": {}, "andrea": {"workspace": "/x/andrea"}}
        out = roster_mod.roster({"departments": []}, config={"agents": {"entries": entries}}, jobs=[])
        self.assertNotIn("andrea", out["retire_allow_list"])

    def test_kept_agents_dedup_by_id(self):
        state = {"keptAgents": [{"id": "andrea", "reason": "one"}, {"id": "andrea", "reason": "two"}]}
        entries = {"main": {}, "andrea": {"workspace": "/x/andrea"}}
        out = roster_mod.roster(state, config={"agents": {"entries": entries}}, jobs=[])
        self.assertEqual([h["id"] for h in out["custom_heads"]].count("andrea"), 1)


class D2D3Converter(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="fable-d-"))
        cls.stub = cls.tmp / "bin"
        cls.stub.mkdir()
        cls.base = build_tree(cls.tmp / "base" / ".openclaw", cls.stub)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def fresh(self, name):
        write_json(self.stub / "jobs.json", [
            {"id": "rr1", "name": "rr-repair-desk-nightly", "agent": "dept-rescue-rangers"},
            {"id": "j1", "name": "client-daily-digest", "agent": "dept-video"},
            {"id": "j2", "name": "client-weekly", "agent": "dept-marketing"},
        ])
        dst = self.tmp / (name + "-" + uuid.uuid4().hex[:6]) / ".openclaw"
        shutil.copytree(self.base, dst)
        return dst

    def run_conv(self, root, *args):
        env = dict(os.environ)
        env["HOME"] = str(Path(root).parent)
        env["PATH"] = str(self.stub) + os.pathsep + env.get("PATH", "")
        env["STUB_BOX"] = str(root)
        env["STUB_JOBS"] = str(self.stub / "jobs.json")
        for key in ("OPENCLAW_ROOT", "OC_ROOT", "OC_CONFIG", "MASTER_FILES_DIR",
                    "ZERO_HUMAN_COMPANY_DIR", "WORKFORCE_BUILD_STATE_FILE"):
            env.pop(key, None)
        return subprocess.run(
            [sys.executable, "-I", str(CONVERTER), "--root", str(root), *args],
            capture_output=True, text=True, timeout=300, env=env)

    def state(self, root):
        return json.loads((Path(root) / "workspace" / ".workforce-build-state.json").read_text())

    def _add_live_custom(self, root, slug="client-success"):
        """A declared client department whose head is live and has a folder."""
        state_path = Path(root) / "workspace" / ".workforce-build-state.json"
        st = json.loads(state_path.read_text())
        st.setdefault("customDepartments", []).append({"slug": slug, "name": slug.title()})
        st.setdefault("departments", []).append({"slug": slug, "status": "done"})
        write_json(state_path, st)
        ws = Path(root) / "workspace" / "departments" / slug
        ws.mkdir(parents=True, exist_ok=True)
        (ws / "MEMORY.md").write_text("# %s memory\n" % slug, encoding="utf-8")
        (ws / "memory").mkdir(exist_ok=True)
        cfg_path = Path(root) / "openclaw.json"
        cfg = json.loads(cfg_path.read_text())
        cfg["agents"]["entries"]["dept-%s" % slug] = {
            "name": "Head Of %s" % slug.title(), "workspace": str(ws)}
        write_json(cfg_path, cfg)
        return "dept-%s" % slug

    def _fold_in_process(self, root, agent_id, head_id):
        saved = dict(os.environ)
        os.environ.update(HOME=str(Path(root).parent), STUB_BOX=str(root),
                          STUB_JOBS=str(self.stub / "jobs.json"),
                          PATH=str(self.stub) + os.pathsep + saved.get("PATH", ""))
        try:
            conv = _load("conv_d_" + uuid.uuid4().hex[:6], CONVERTER)
            box = conv.Box(root)
            word, why = conv._fold_one(box, box.rc(), agent_id, head_id)
            return conv, box, word, why
        finally:
            os.environ.clear()
            os.environ.update(saved)

    def _check_json(self, root):
        chk = self.run_conv(root, "--check", "--json")
        return chk, json.loads(chk.stdout[chk.stdout.find("{"):chk.stdout.rfind("}") + 1])

    def _converted_box(self, name):
        root = self.fresh(name)
        proc = self.run_conv(root, "--apply", "--phase", "convert")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        return root

    # D1: state.departments lists general-purpose-1 and its folder exists.
    def test_d1_would_add_empty_for_undelcared_machine_row(self):
        root = self._converted_box("d1row")
        state_path = Path(root) / "workspace" / ".workforce-build-state.json"
        st = json.loads(state_path.read_text())
        st.setdefault("departments", []).append({"slug": "general-purpose-1", "status": "done"})
        write_json(state_path, st)
        folder = Path(root) / "workspace" / "departments" / "general-purpose-1"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "MEMORY.md").write_text("# general-purpose-1\n", encoding="utf-8")
        chk, data = self._check_json(root)
        self.assertEqual(data["would_add"], [],
                         "an undeclared machine row became a head to add: %s" % data["would_add"])
        self.assertIn("general-purpose-1", data["unknown_departments"])

    # D2: fold dept-client-success; --check stops wanting to add it back;
    # rollback lifts the suppression and writes keptAgents.
    def test_d2_fold_records_convert_retired_and_check_suppresses(self):
        root = self._converted_box("d2fold")
        head = self._add_live_custom(root)
        conv, box, word, why = self._fold_in_process(root, head, "dept-customer-success")
        self.assertEqual(word, "ok", why)
        st = self.state(root)
        rows = st.get("convertRetired") or []
        self.assertTrue(any(r.get("id") == head for r in rows),
                        "a fold must write convertRetired: %r" % rows)
        chk, data = self._check_json(root)
        self.assertNotIn(head, data.get("would_add") or [],
                         "--check must not re-add a converter-retired department")
        self.assertEqual(data.get("would_add"), [])

    def test_d2_rollback_removes_convert_retired(self):
        root = self._converted_box("d2rb")
        head = self._add_live_custom(root)
        conv, box, word, why = self._fold_in_process(root, head, "dept-customer-success")
        self.assertEqual(word, "ok", why)
        self.assertTrue(any(r.get("id") == head for r in self.state(root).get("convertRetired") or []))
        proc = self.run_conv(root, "--rollback", "--only", head)
        self.assertIn(proc.returncode, (0, 1, 3), proc.stdout + proc.stderr)
        st = self.state(root)
        self.assertFalse(any((r.get("id") if isinstance(r, dict) else r) == head
                             for r in st.get("convertRetired") or []),
                         "rollback --only must remove the convertRetired row")
        # D3: rollback --only writes a keptAgents row for that id.
        kept = st.get("keptAgents") or []
        row = next((r for r in kept if isinstance(r, dict) and r.get("id") == head), None)
        self.assertIsNotNone(row, "rollback --only must write keptAgents")
        self.assertEqual(row.get("reason"), "restored by rollback --only")
        self.assertTrue(row.get("utc") and row.get("by"))
        # Suppression lifted: the declaration plans the head again.
        saved = dict(os.environ)
        os.environ.update(HOME=str(Path(root).parent), STUB_BOX=str(root),
                          STUB_JOBS=str(self.stub / "jobs.json"),
                          PATH=str(self.stub) + os.pathsep + saved.get("PATH", ""))
        try:
            plan = conv._plan_for(box)
        finally:
            os.environ.clear()
            os.environ.update(saved)
        self.assertIn(head, [h["id"] for h in plan.get("custom_heads") or []],
                      "rollback must lift the convertRetired suppression")

    def test_d3_keep_and_unkeep_commands(self):
        root = self.fresh("d3keep")
        proc = self.run_conv(root, "--keep", "andrea", "--reason", "person line")
        # andrea is not live -> refused
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        self.assertIn("not live", proc.stdout)
        # add a live bare id
        cfg_path = Path(root) / "openclaw.json"
        cfg = json.loads(cfg_path.read_text())
        cfg["agents"]["entries"]["andrea"] = {"name": "Andrea",
                                              "workspace": str(Path(root) / "workspace" / "andrea")}
        write_json(cfg_path, cfg)
        proc = self.run_conv(root, "--keep", "andrea", "--reason", "person line")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        st = self.state(root)
        row = next(r for r in st.get("keptAgents") or [] if r.get("id") == "andrea")
        self.assertEqual(row.get("reason"), "person line")
        self.assertTrue(row.get("by") and row.get("utc"))
        # re-keep: no duplicate
        self.run_conv(root, "--keep", "andrea", "--reason", "person line")
        self.assertEqual(len([r for r in self.state(root).get("keptAgents") or []
                              if r.get("id") == "andrea"]), 1)
        # unkeep
        proc = self.run_conv(root, "--unkeep", "andrea")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertFalse([r for r in self.state(root).get("keptAgents") or []
                          if r.get("id") == "andrea"])

    def test_d2_mark_retired_is_idempotent(self):
        mod = _load("conv_d2m", CONVERTER)
        st = {}
        mod._mark_retired(st, "dept-x", "dept-head")
        mod._mark_retired(st, "dept-x", "dept-head")
        self.assertEqual(len(st["convertRetired"]), 1)
        self.assertEqual(st["convertRetired"][0]["slug"], "x")
        self.assertEqual(st["convertRetired"][0]["head"], "dept-head")
        self.assertTrue(st["convertRetired"][0]["utc"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
