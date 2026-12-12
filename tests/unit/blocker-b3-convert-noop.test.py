#!/usr/bin/env python3
"""BLOCKER B3: core-company-convert.py second --apply must be a no-op.

Final-proof defect: run 2 refreshed dept-general-task memory paths
(agents hash b3b88fbd->2504aab7), rewrote AGENTS.md/TOOLS.md on 10 heads,
master-files count 27764->27775. Root causes guarded here:
  - _config_write rewrote openclaw.json even when the mutate changed
    nothing (CEO write on a converged box) -- mtime/inode churn.
  - _write_json / _state_update rewrote equal content unconditionally.
  - heal counted already-recorded copies again in files_moved.
Equal-content writes now skip; memory-path refresh only on a real delta.

Run: python3 -I tests/unit/blocker-b3-convert-noop.test.py
"""
from __future__ import annotations
import importlib.util, json, os, sys, tempfile, unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
CONVERTER = REPO / "23-ai-workforce-blueprint" / "scripts" / "core-company-convert.py"


def load_converter():
    spec = importlib.util.spec_from_file_location("conv_b3", CONVERTER)
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    return m


class _Box:
    def __init__(self, root):
        self.root = Path(root)
        self.config = self.root / "openclaw.json"
        self.agents = self.root / "agents"
        self.state = self.root / "workspace" / ".workforce-build-state.json"
        self.receipt = self.root / "workspace" / ".core-company-convert.receipt.json"
    def cfg(self):
        return load_converter_cached.load_config_strict(self.config)


load_converter_cached = None


class B3Noop(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        global load_converter_cached
        cls.m = load_converter()
        load_converter_cached = cls.m

    def _box(self, td):
        root = Path(td)
        depts = root / "workspace" / "departments"
        (depts / "general-task" / "spec1").mkdir(parents=True)
        (depts / "general-task" / "spec1" / "MEMORY.md").write_text("x\n")
        (depts / "general" / "spec2").mkdir(parents=True)
        (depts / "general" / "spec2" / "MEMORY.md").write_text("y\n")
        ws = str(depts / "general-task")
        cfg = {"agents": {"entries": {
            "main": {"name": "CEO", "workspace": str(root / "workspace")},
            "dept-general-task": {
                "name": "Head Of General", "workspace": ws,
                "agentDir": str(root / "agents" / "dept-general-task"),
                "memory": {"search": {"extraPaths": [], "fallback": "gemini"}}},
        }}}
        (root / "openclaw.json").write_text(json.dumps(cfg, indent=2) + "\n")
        (root / "workspace" / ".workforce-build-state.json").write_text(
            json.dumps({"rosterModel": "core-v1", "rosterPhase": "retired"}, indent=2) + "\n")
        return _Box(root)

    def test_config_write_noop_keeps_bytes_and_mtime(self):
        m = self.m
        with tempfile.TemporaryDirectory() as td:
            box = self._box(td)
            before_bytes = box.config.read_bytes()
            before_stat = box.config.stat()
            self.assertTrue(m._config_write(box, lambda cfg: True))
            self.assertEqual(box.config.read_bytes(), before_bytes)
            self.assertEqual(box.config.stat().st_mtime_ns, before_stat.st_mtime_ns)
            self.assertEqual(box.config.stat().st_ino, before_stat.st_ino)
            # a real change still writes
            def rename(cfg):
                cfg["agents"]["entries"]["main"]["name"] = "CEO2"
                return True
            self.assertTrue(m._config_write(box, rename))
            self.assertIn("CEO2", box.config.read_text())

    def test_write_json_and_state_update_equal_skip(self):
        m = self.m
        with tempfile.TemporaryDirectory() as td:
            box = self._box(td)
            cfg = json.loads(box.config.read_text())
            s0 = box.config.stat().st_mtime_ns
            m._write_json(box.config, cfg, sort_keys=False)
            self.assertEqual(box.config.stat().st_mtime_ns, s0)
            st0 = box.state.stat().st_mtime_ns
            m._state_update(box, lambda st: st.update({"rosterModel": "core-v1", "rosterPhase": "retired"}))
            self.assertEqual(box.state.stat().st_mtime_ns, st0)

    def test_write_bytes_if_changed(self):
        m = self.m
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "f.bin"
            self.assertTrue(m._write_bytes_if_changed(p, b"one"))
            s0 = p.stat().st_mtime_ns
            self.assertFalse(m._write_bytes_if_changed(p, b"one"))
            self.assertEqual(p.stat().st_mtime_ns, s0)
            self.assertTrue(m._write_bytes_if_changed(p, b"two"))
            self.assertEqual(p.read_bytes(), b"two")

    def test_memory_refresh_only_on_real_delta(self):
        m = self.m
        with tempfile.TemporaryDirectory() as td:
            box = self._box(td)
            plan = {"heads": [{"id": "dept-general-task", "department": "general-task",
                               "label": "General Task"}], "custom_heads": []}
            changed1 = m._refresh_head_memory_paths(box, {}, plan)
            self.assertEqual(changed1, ["dept-general-task"])
            cfg = json.loads(box.config.read_text())
            eps = cfg["agents"]["entries"]["dept-general-task"]["memory"]["search"]["extraPaths"]
            self.assertEqual(len(eps), 2, eps)  # general-task spec + general shell spec
            bytes1 = box.config.read_bytes()
            stat1 = box.config.stat().st_mtime_ns
            changed2 = m._refresh_head_memory_paths(box, {}, plan)
            self.assertEqual(changed2, [])
            self.assertEqual(box.config.read_bytes(), bytes1)
            self.assertEqual(box.config.stat().st_mtime_ns, stat1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
