#!/usr/bin/env python3
"""ROW A8: the owner names a head or adds a department, and the CEO does it.

Order A8 (status ON-MAIN-NOT-ON-MAC): "Owner says 'name my marketing head
Tom' or 'add a department' and the CEO does it". The audit's gap: the CEO's
files never mention the two tools; the CEO block was never written.

This file proves the two halves that are testable offline:

  A8-1  The CEO's stamped block names both owner tools, with the exact
        invocation the owner (through the CEO) has to run: the add-a-department
        tool and the give-a-head-a-name tool.
  A8-2  The name tool actually names the marketing head Tom: core_roster.py
        --name-set marketing-growth Tom records company.agentNames and the
        rendered title is "Head Of Marketing & Growth - Tom", and the stamped
        CEO block then lists that head under that name.
  A8-3  core_files.py --check reports whether the CEO's live SOUL carries the
        stamped block at all (CEO-BLOCK-ON-BOX), so "the CEO block was never
        written" is measurable on any box, not a claim.
  A8-4  The block is actually written on a box whose own SOUL is already over
        the limit: the stamp is budgeted by the block alone, the client's own
        text is kept whole, and a second run changes nothing. (The live
        operator Mac measured 6,508 characters of own text and 3,000 limit;
        main refused every stamp, which is why the tools were never named.)

Run:
    TMPDIR=<lane>/tmp python3 -I -B test_row_a8_ceo_owner_tools.py
"""
import contextlib
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
FILES = HERE / "core_files.py"
AGENT_FILES = HERE / "core_agent_files.py"
ROSTER = HERE / "core_roster.py"
ADD_DEPARTMENT = HERE.parent.parent / "32-command-center-setup" / "scripts" / "add-department.sh"


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestCeoBlockNamesTheTwoOwnerTools(unittest.TestCase):
    def test_a8_1_block_names_both_owner_tools(self):
        files = _load("a8_agent_files", AGENT_FILES)
        block = files.render_ceo_soul_block("Grow to ten clients.", "7:30 AM Eastern")
        self.assertIn("add-department.sh", block)
        self.assertIn("core_roster.py --name-set", block)

    def test_a8_1_the_two_tools_exist_where_the_block_points(self):
        self.assertTrue(ADD_DEPARTMENT.is_file(),
                        "add-department.sh must exist where the CEO block says it is")
        text = ROSTER.read_text(encoding="utf-8")
        self.assertIn("--name-set", text)


class TestNameSetNamesTheMarketingHeadTom(unittest.TestCase):
    def test_a8_2_name_set_records_tom_and_the_block_lists_him(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / "state.json"
            state.write_text(json.dumps({"company": {"agentNames": {}}}), encoding="utf-8")
            env = dict(os.environ)
            env["HOME"] = tmp
            env["TMPDIR"] = tmp
            result = subprocess.run(
                [sys.executable, "-I", "-B", str(ROSTER),
                 "--name-set", "marketing-growth", "Tom", "--state", str(state)],
                capture_output=True, text=True, env=env, check=False)
            self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
            self.assertEqual(result.stdout.strip(), "Head Of Marketing & Growth - Tom")
            recorded = json.loads(state.read_text(encoding="utf-8"))
            self.assertEqual(recorded["company"]["agentNames"]["marketing-growth"], "Tom")

            files = _load("a8_agent_files_2", AGENT_FILES)
            block = files.render_ceo_soul_block(
                "Grow.", "7:30 AM Eastern",
                heads=[{"department": "marketing-growth",
                        "name": "Head Of Marketing & Growth - Tom"}])
            self.assertIn("marketing-growth: Head Of Marketing & Growth - Tom", block,
                          "the CEO's block lists the head under the name the owner gave")


def _run_core_files(*flags):
    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer), contextlib.redirect_stderr(buffer):
        files = _load("a8_core_files", FILES)
        code = files.main(list(flags))
    return code, buffer.getvalue()


class TestCeoBlockOnBoxIsMeasurable(unittest.TestCase):
    def _box(self, root, soul_text):
        (root / "departments").mkdir(parents=True)
        ceo_ws = root / "ceo"
        ceo_ws.mkdir()
        for name in ("AGENTS.md", "TOOLS.md", "USER.md"):
            (ceo_ws / name).write_text("shared\n", encoding="utf-8")
        (ceo_ws / "SOUL.md").write_text(soul_text, encoding="utf-8")
        (ceo_ws / "IDENTITY.md").write_text("# CEO\n", encoding="utf-8")
        (ceo_ws / "MEMORY.md").write_text("# memory\n", encoding="utf-8")
        state = root / "state.json"
        state.write_text(json.dumps({"companySlug": "testco"}), encoding="utf-8")
        config = root / "openclaw.json"
        config.write_text(json.dumps({
            "agents": {"entries": {"main": {"workspace": str(ceo_ws),
                                            "subagents": {"allowAgents": ["*"]}}}},
            "tools": {"sessions": {"visibility": "all"},
                      "agentToAgent": {"enabled": True, "allow": ["*"]}},
        }), encoding="utf-8")
        return config, state

    def test_a8_3_check_reports_a_ceo_soul_without_the_stamped_block(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "box"
            config, state = self._box(root, "# CEO\n\nMy own words.\n")
            old = os.environ.get("HOME")
            os.environ["HOME"] = tmp
            try:
                code, out = _run_core_files("--check", "--root", str(root),
                                            "--config", str(config), "--state", str(state))
            finally:
                if old is None:
                    os.environ.pop("HOME", None)
                else:
                    os.environ["HOME"] = old
            self.assertIn("CEO-BLOCK-ON-BOX", out,
                          "the check must say whether the CEO's live SOUL has the block")
            self.assertIn("not-written", out)

    def test_a8_3_check_says_written_when_the_block_is_there(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "box"
            files = _load("a8_agent_files_3", AGENT_FILES)
            block = files.render_ceo_soul_block("Grow.", "7:30 AM Eastern")
            config, state = self._box(root, "# CEO\n\n" + block)
            old = os.environ.get("HOME")
            os.environ["HOME"] = tmp
            try:
                code, out = _run_core_files("--check", "--root", str(root),
                                            "--config", str(config), "--state", str(state))
            finally:
                if old is None:
                    os.environ.pop("HOME", None)
                else:
                    os.environ["HOME"] = old
            self.assertIn("CEO-BLOCK-ON-BOX", out)
            self.assertIn("written", out)
            self.assertNotIn("not-written", out)


class TestCeoBlockIsWrittenEvenPastTheLimit(unittest.TestCase):
    def test_a8_4_over_limit_soul_still_gets_the_block_text_kept(self):
        files = _load("a8_agent_files_4", AGENT_FILES)
        with tempfile.TemporaryDirectory() as tmp:
            soul = Path(tmp) / "SOUL.md"
            own = ("# How I work\n\n" + "My own sentence. " * 400 + "\n")
            self.assertGreater(files.ceo_soul_size(own), files.CEO_SOUL_LIMIT,
                               "the fixture must model the live Mac: over 3,000")
            soul.write_text(own, encoding="utf-8")
            outcome = files.write_ceo_soul(soul, "Grow.", "7:30 AM Eastern")
            self.assertEqual(outcome, "updated",
                             "an over-limit own text must not stop the CEO block")
            after = soul.read_text(encoding="utf-8")
            self.assertIn("<!-- CORE-05:BEGIN CEO-SOUL -->", after)
            self.assertIn("add-department.sh", after)
            self.assertIn("core_roster.py --name-set", after)
            self.assertIn(own.rstrip("\n"), after, "the owner's own text is kept whole")
            self.assertEqual(files.write_ceo_soul(soul, "Grow.", "7:30 AM Eastern"),
                             "unchanged", "a second run changes nothing")


if __name__ == "__main__":
    unittest.main(verbosity=2)
