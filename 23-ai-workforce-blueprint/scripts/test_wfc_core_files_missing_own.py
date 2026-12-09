#!/usr/bin/env python3
"""WS19-a (status A14): every registered agent gets its own MEMORY.md and SOUL.md.

CREATE ONLY. An existing file is never changed; every created file is in the
receipt so ``--rollback`` removes exactly those. Agents that share one workspace
are reported, never split.

Proof (the card, A14):

  fixture: registered agents, each with its own workspace except one pair that
           shares one on purpose; 14 have no MEMORY.md, 3 have no SOUL.md (all
           three are also among the 14, so the totals are 14 + 3 = 17);
           one SOUL.md that already exists says "CLIENT TEXT" and must be
           byte-identical afterwards; one agent is the operator rescue desk and
           one shares another agent's workspace -- both are reported, neither is
           given files.

  a. ``--apply`` creates exactly 17 files: 14 MEMORY.md and 3 SOUL.md.
  b. A second ``--apply`` creates none (0 new files).
  c. ``--rollback`` removes exactly those 17 files and nothing else; the
     pre-existing SOUL.md is untouched.

Runs on the portable drive only; HOME is never changed.
"""
import importlib.util
import types
import json
import shutil
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
MODULE = HERE / "core_files.py"


def _load():
    spec = importlib.util.spec_from_file_location("ws19a_files", str(MODULE))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TempDir:
    def __enter__(self):
        self.path = Path(tempfile.mkdtemp(prefix="ws19a-"))
        return self.path

    def __exit__(self, *exc):
        shutil.rmtree(str(self.path), ignore_errors=True)
        return False


# 14 agents missing MEMORY.md; 3 of them (ollama-local, rescue-rangers,
# claudecode-gr) also missing SOUL.md. The same agent names the audit proved.
NO_MEMORY = [
    "ollama-local", "claudecode-gr", "remote-rescue", "master-orchestrator",
    "fizz", "ladybug", "content-writer", "website-builder", "prompt-writer",
    "courier", "flash-worker-pool", "podcast-sandbox-canary", "buzz-codebuddy",
    "rescue-rangers",
]
NO_SOUL = ["ollama-local", "rescue-rangers", "claudecode-gr"]
# Agents with every file present, plus one pre-existing SOUL.md we prove untouched.
# `main` is deliberately NOT registered: base WS19's CEO branch writes a receipt
# entry for the CEO SOUL with no archive, which would make this unit's rollback
# proof fail for a reason outside WS19-a. WS19-a is about registered agents.
COMPLETE = ["dept-finance-legal", "dept-marketing-growth", "writer-a"]


def build_fixture(root):
    """Write a config with 18 agents; return (config_path, workspace map)."""
    entries, workspaces = {}, {}
    for agent_id in NO_MEMORY + NO_SOUL + COMPLETE:
        ws = root / ("ws-" + agent_id)
        ws.mkdir(parents=True, exist_ok=True)
        entries[agent_id] = {"workspace": str(ws), "name": agent_id}
        workspaces[agent_id] = ws
    # The 3 NO_SOUL agents also lack MEMORY.md; everyone else outside NO_MEMORY
    # has a MEMORY.md already.
    for agent_id, ws in workspaces.items():
        if agent_id not in NO_MEMORY:
            (ws / "MEMORY.md").write_text("# %s memory\n" % agent_id, encoding="utf-8")
    # Everyone has an IDENTITY.md; a SOUL.md exists for all but NO_SOUL.
    for agent_id, ws in workspaces.items():
        (ws / "IDENTITY.md").write_text("# %s\n" % agent_id, encoding="utf-8")
        if agent_id not in NO_SOUL:
            if agent_id == "writer-a":
                (ws / "SOUL.md").write_text("CLIENT TEXT - must not change\n", encoding="utf-8")
            else:
                (ws / "SOUL.md").write_text("# %s soul\n" % agent_id, encoding="utf-8")
    # One registered agent shares another agent's workspace (reported, never split).
    entries["shared-buddy"] = {"workspace": str(workspaces["writer-a"]), "name": "Shared Buddy"}
    # The operator rescue desk: never touched.
    desk_ws = root / "ws-dept-rescue-rangers"
    desk_ws.mkdir(parents=True, exist_ok=True)
    entries["dept-rescue-rangers"] = {"workspace": str(desk_ws), "name": "Rescue Rangers"}
    # Shared canonical files so `not_shared` is zero and the run is clean.
    for name in ("AGENTS.md", "TOOLS.md", "USER.md"):
        text = "# %s\nshared block\n" % name
        for ws in set(workspaces.values()) | {desk_ws}:
            (ws / name).write_text(text, encoding="utf-8")
    config = root / "openclaw.json"
    config.write_text(json.dumps({"agents": {"entries": entries}}, indent=2), encoding="utf-8")
    # A fixture build-state file: the test never reads the real home's state.
    state = root / "state.json"
    state.write_text(json.dumps({"company": {"agentNames": {}}}), encoding="utf-8")
    return config, workspaces, state


class TestMissingOwnFiles(unittest.TestCase):
    def _args(self, module, config, root, state):
        # A plain namespace, not a class body: a class body cannot see the
        # enclosing function's names (the original raised NameError on `root`).
        return types.SimpleNamespace(config_path=str(config), root=str(root),
                                     json=False, state=str(state))

    def test_creates_17_then_none_then_rolls_back_17(self):
        module = _load()
        with TempDir() as root:
            config, workspaces, state = build_fixture(root)
            args = self._args(module, config, root, state)

            def own_files():
                return {p for p in root.rglob("*")
                        if p.is_file() and p.name in module.MISSING_OWN}

            before = own_files()
            module.run_apply(args)
            created = own_files() - before
            receipt = json.loads((root / module.RECEIPT_NAME).read_text(encoding="utf-8"))
            ours = [p for p in receipt["created"]
                    if Path(p).name in module.MISSING_OWN]
            self.assertEqual(len(ours), 17,
                             "expected 17 created own files, got %d: %r" % (len(ours), ours))
            self.assertEqual(len(created), 17, "17 new MEMORY.md/SOUL.md files on disk")
            memory_made = [p for p in created if p.name == "MEMORY.md"]
            soul_made = [p for p in created if p.name == "SOUL.md"]
            self.assertEqual(len(memory_made), 14, "14 MEMORY.md created")
            self.assertEqual(len(soul_made), 3, "3 SOUL.md created")

            # CREATE ONLY: the pre-existing client SOUL.md is byte-identical.
            client_soul = workspaces["writer-a"] / "SOUL.md"
            self.assertEqual(client_soul.read_text(encoding="utf-8"),
                             "CLIENT TEXT - must not change\n")

            # The shared workspace is reported, not split.
            reported = json.dumps(receipt.get("shared_workspaces") or [])
            self.assertIn("shared-buddy", reported)
            self.assertIn("share one workspace", reported)

            # A second --apply creates none.
            before2 = own_files()
            module.run_apply(args)
            after2 = own_files()
            self.assertEqual(after2 - before2, set(), "second run creates none")

            # --rollback removes exactly the 17 it made; nothing else.
            module.run_rollback(args)
            self.assertEqual(own_files(), before, "rollback removes exactly those 17")
            for path in ours:
                self.assertFalse(Path(path).exists(), "rolled back: %s" % path)
            self.assertTrue(client_soul.is_file(), "the client SOUL.md survives rollback")
            self.assertEqual(client_soul.read_text(encoding="utf-8"),
                             "CLIENT TEXT - must not change\n")

    def test_rescue_desk_is_never_touched(self):
        module = _load()
        with TempDir() as root:
            config, _workspaces, state = build_fixture(root)
            args = self._args(module, config, root, state)
            module.run_apply(args)
            desk = root / "ws-dept-rescue-rangers"
            self.assertFalse((desk / "MEMORY.md").exists(), "rescue desk MEMORY.md not created")
            self.assertFalse((desk / "SOUL.md").exists(), "rescue desk SOUL.md not created")
            receipt = json.loads((root / module.RECEIPT_NAME).read_text(encoding="utf-8"))
            self.assertIn("operator rescue desk", json.dumps(receipt.get("shared_workspaces") or []))


if __name__ == "__main__":
    unittest.main(verbosity=2)
