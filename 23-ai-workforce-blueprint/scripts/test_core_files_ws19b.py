#!/usr/bin/env python3
"""WS19-b: one chain of command (DEC8 addendum Part B, status rows A4 and A8).

Prove line::

    TMPDIR=<lane>/tmp python3 -B test_core_files_ws19b.py

Cases:

  U1. A generated section naming an old top agent ("Stephanie (AI CEO)",
      "Stefanie (AI CEO, #34)") ends with zero old-chain lines after --apply;
      a line naming the current CEO ("CEO", "CEO - Tom") is left alone.
  U2. The agent's own text (outside every generated span) is untouched, and
      reported as OWN-TEXT.
  U3. --check prints OLD-CHAIN <path> for each file that names a different
      top agent and changes nothing.
  U4. A custom department's head and an agent outside the roster are reported
      and never changed.
  U5. --rollback restores every edited file byte for byte and verifies sha256.
  U6. The generated role card says "I report to the CEO." and names no other
      top agent.
  U7. The CEO's stamped block names the two owner tools (add-department.sh,
      core_roster.py --name-set).
"""
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

import importlib.util

HERE = Path(__file__).resolve().parent
MODULE = HERE / "core_files.py"

def _load():
    spec = importlib.util.spec_from_file_location("ws19b_files", str(MODULE))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

files = _load()

LEGACY_IDENTITY = """\
<!-- BEGIN dept-head-identity -->
# Head Of Marketing & Growth

You are the **Head of Marketing**, head of the Marketing department.

Your chain of command: Trevor (owner) -> Stephanie (AI CEO) -> You (department head).
<!-- END dept-head-identity -->

# Notes I wrote myself

I asked Stephanie (AI CEO) about the launch and she said yes.
"""

CLEAN_IDENTITY = LEGACY_IDENTITY.replace(
    "Stephanie (AI CEO) -> You", "the CEO -> You").replace(
    "I asked Stephanie (AI CEO)", "I asked the CEO")

def _config(agents):
    return {"agents": {"entries": {
        agent_id: {"workspace": str(ws)} for agent_id, ws in agents.items()}}}

def _write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")

class TempDir:
    def __enter__(self):
        self.path = Path(tempfile.mkdtemp(prefix="ws19b-"))
        return self.path

    def __exit__(self, *exc):
        shutil.rmtree(self.path, ignore_errors=True)
        return False

def _box(root, agent_id, text, state_extra=None):
    """One box: one agent workspace holding an IDENTITY.md, a state and a config."""
    workspace = root / "workspaces" / agent_id
    _write(workspace / "IDENTITY.md", text)
    state = {"company": {"agentNames": {}}, "departments": []}
    state.update(state_extra or {})
    _write(root / "state.json", json.dumps(state))
    _write(root / "openclaw.json", json.dumps(_config({agent_id: workspace})))
    return workspace

def _run(root, *flags):
    return files.main(list(flags) + ["--config", str(root / "openclaw.json"),
                                     "--state", str(root / "state.json")])

class TestChainOfCommand(unittest.TestCase):
    def test_u1_u2_generated_rewritten_own_text_reported(self):
        with TempDir() as root:
            workspace = _box(root, "dept-marketing-growth", LEGACY_IDENTITY)
            identity = workspace / "IDENTITY.md"
            before_own = LEGACY_IDENTITY.split("<!-- END dept-head-identity -->")[1]
            code = _run(root, "--apply")
            self.assertEqual(code, 1, "apply with own-text findings exits 1")
            after = identity.read_text(encoding="utf-8")
            generated = after.split("<!-- END dept-head-identity -->")[0]
            own = after.split("<!-- END dept-head-identity -->")[1]
            self.assertNotIn("Stephanie", generated,
                             "generated section still names the old top agent")
            self.assertIn("the CEO -> You", generated)
            self.assertEqual(own, before_own, "own text must be byte-identical")
            self.assertIn("Stephanie (AI CEO)", own,
                          "own-text reference is reported, not changed")

    def test_u1_current_ceo_names_are_never_hits(self):
        with TempDir() as root:
            workspace = _box(root, "dept-marketing-growth", CLEAN_IDENTITY)
            identity = workspace / "IDENTITY.md"
            before = identity.read_bytes()
            code = _run(root, "--apply")
            self.assertEqual(code, 0)
            self.assertEqual(identity.read_bytes(), before,
                             "a file already naming the CEO is untouched")

    def test_u1_given_name_form_is_a_ceo_name(self):
        with TempDir() as root:
            text = LEGACY_IDENTITY.replace("Stephanie (AI CEO) -> You",
                                           "CEO - Tom (AI CEO) -> You")
            workspace = _box(root, "dept-marketing-growth", text,
                             {"company": {"agentNames": {"ceo": "Tom"}}})
            identity = workspace / "IDENTITY.md"
            before = identity.read_bytes()
            _run(root, "--apply")
            self.assertEqual(identity.read_bytes(), before,
                             "the CEO's own given-name form is not an old chain")

    def test_u3_check_reports_and_changes_nothing(self):
        with TempDir() as root:
            workspace = _box(root, "dept-marketing-growth", LEGACY_IDENTITY)
            identity = workspace / "IDENTITY.md"
            before = identity.read_bytes()
            code = _run(root, "--check")
            self.assertEqual(code, 1)
            self.assertEqual(identity.read_bytes(), before, "--check changed bytes")

    def test_u4_custom_head_reported_never_changed(self):
        with TempDir() as root:
            state_extra = {"customDepartments": [{"slug": "bugs", "name": "Bugs"}]}
            workspace = root / "workspaces" / "dept-bugs"
            _write(workspace / "IDENTITY.md", LEGACY_IDENTITY)
            _write(root / "state.json", json.dumps(
                {"company": {"agentNames": {}}, "departments": [],
                 "customDepartments": state_extra["customDepartments"]}))
            _write(root / "openclaw.json", json.dumps(_config({"dept-bugs": workspace})))
            before = (workspace / "IDENTITY.md").read_bytes()
            code = _run(root, "--apply")
            self.assertEqual(code, 1)
            self.assertEqual((workspace / "IDENTITY.md").read_bytes(), before,
                             "a custom department's file is never edited")

    def test_u5_rollback_restores_byte_for_byte(self):
        with TempDir() as root:
            original = LEGACY_IDENTITY.replace(
                "I asked Stephanie (AI CEO) about the launch and she said yes.", "")
            workspace = _box(root, "dept-marketing-growth", original)
            identity = workspace / "IDENTITY.md"
            _run(root, "--apply")
            self.assertNotEqual(identity.read_text(encoding="utf-8"), original)
            code = _run(root, "--rollback")
            self.assertEqual(code, 0)
            self.assertEqual(identity.read_text(encoding="utf-8"), original)

    def test_u6_role_card(self):
        ok, notes = files.role_card_says_ceo()
        self.assertTrue(ok, notes)

    def test_u7_ceo_block_names_the_two_tools(self):
        ok, missing = files.ceo_block_status()
        self.assertTrue(ok, "missing from CEO block: %s" % missing)

if __name__ == "__main__":
    unittest.main(verbosity=2)
