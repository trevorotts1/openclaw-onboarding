#!/usr/bin/env python3
"""WS19-b: one chain of command (DEC8 addendum Part B, status rows A4 and A8).

This unit was built against its own ``core_files.py``; WS19-a built the same
path from a different base. The two are INTEGRATED into one tool (base WS19 +
WS19-a's create-only own files + WS19-b's chain work), so this file targets the
merged CLI: every case below is WS19-b's, unchanged in intent, with ``--root``
and the base tool's exit codes/format where the merged tool differs. The
return codes are the base WS19 tool's contract (0 clean, 1 check found work,
2 refused, 4 failed); ``--apply`` does not fail on the own-text findings it
reports, and this file proves that with the printed lines instead.

Prove line::

    TMPDIR=<lane>/tmp python3 -B test_core_files_ws19b.py

Cases:

  U1. A generated section naming an old top agent ("OldPersona (AI CEO)",
      "OldPersona (AI CEO, #34)") ends with zero old-chain lines after --apply;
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
      core_roster.py --name-set), and --check says whether that block is on the
      live CEO SOUL (CEO-BLOCK-ON-BOX) -- ROW A8's own measurement.
"""
import contextlib
import importlib.util
import io
import json
import shutil
import tempfile
import unittest
from pathlib import Path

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

Your chain of command: Trevor (owner) -> OldPersona (AI CEO) -> You (department head).
<!-- END dept-head-identity -->

# Notes I wrote myself

I asked OldPersona (AI CEO) about the launch and she said yes.
"""

CLEAN_IDENTITY = LEGACY_IDENTITY.replace(
    "OldPersona (AI CEO) -> You", "the CEO -> You").replace(
    "I asked OldPersona (AI CEO)", "I asked the CEO")

SHARED = "# AGENTS.md\nshared block\n"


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
        shutil.rmtree(str(self.path), ignore_errors=True)
        return False


def _box(root, agent_id, text, state_extra=None):
    """One box: a workspace root, the agent's workspace, a state and a config."""
    workspace = root / "departments" / agent_id.replace("dept-", "")
    _write(workspace / "IDENTITY.md", text)
    for name in ("AGENTS.md", "TOOLS.md", "USER.md"):
        _write(workspace / name, SHARED)
    state = {"company": {"agentNames": {}}, "departments": []}
    state.update(state_extra or {})
    _write(root / "state.json", json.dumps(state))
    _write(root / "openclaw.json", json.dumps(_config({agent_id: workspace})))
    return workspace


def _run(root, *flags):
    """Run the tool in-process; return (exit code, stdout+stderr)."""
    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer), contextlib.redirect_stderr(buffer):
        code = files.main(list(flags) + ["--root", str(root),
                                         "--config", str(root / "openclaw.json"),
                                         "--state", str(root / "state.json")])
    return code, buffer.getvalue()


class TestChainOfCommand(unittest.TestCase):
    def test_u1_u2_generated_rewritten_own_text_reported(self):
        with TempDir() as root:
            workspace = _box(root, "dept-marketing-growth", LEGACY_IDENTITY)
            identity = workspace / "IDENTITY.md"
            before_own = LEGACY_IDENTITY.split("<!-- END dept-head-identity -->")[1]
            _run(root, "--apply")
            after = identity.read_text(encoding="utf-8")
            generated = after.split("<!-- END dept-head-identity -->")[0]
            self.assertNotIn("OldPersona", generated,
                             "generated section still names the old top agent")
            self.assertIn("the CEO -> You", generated)
            # The base WS19 tool also puts its own short role card at the end;
            # WS19-b's own text is what sits between the legacy END marker and
            # that card, and it must be byte-identical.
            own = after.split("<!-- END dept-head-identity -->")[1]
            own = own.split("\n# Head Of Marketing & Growth\n")[0]
            self.assertEqual(own, before_own, "own text must be byte-identical")
            self.assertIn("OldPersona (AI CEO)", own,
                          "own-text reference is reported, not changed")
            code, out = _run(root, "--check")
            self.assertIn("OWN-TEXT", out)
            self.assertIn("line 11: OldPersona (AI CEO)", out)

    def test_u1_current_ceo_names_are_never_hits(self):
        # A file that already names the CEO has nothing for the chain fix to
        # rewrite. (The base WS19 tool still puts its own role card in on
        # --apply; that is its unit's behaviour, not this one's, so the proof
        # here is that the chain fix reports and writes nothing.)
        with TempDir() as root:
            workspace = _box(root, "dept-marketing-growth", CLEAN_IDENTITY)
            identity = workspace / "IDENTITY.md"
            code, out = _run(root, "--check")
            self.assertNotIn("OLD-CHAIN", out)
            self.assertIn("chain_gen=0", out)
            _run(root, "--apply")
            receipt = json.loads((root / files.RECEIPT_NAME).read_text(encoding="utf-8"))
            self.assertEqual(receipt.get("chain"), [],
                             "no chain edit was recorded for a clean file")
            self.assertIn("the CEO -> You",
                          identity.read_text(encoding="utf-8").split(
                              "<!-- END dept-head-identity -->")[0])

    def test_u1_given_name_form_is_a_ceo_name(self):
        text = LEGACY_IDENTITY.replace("OldPersona (AI CEO) -> You",
                                       "CEO - Tom (AI CEO) -> You")
        names = files._ceo_names({"company": {"agentNames": {"ceo": "Tom"}}})
        hits = files.chain_hits(text, names)
        self.assertTrue(all("OldPersona" in hit["text"] for hit in hits),
                        "the CEO's own given-name form is not an old chain")

    def test_u3_check_reports_and_changes_nothing(self):
        with TempDir() as root:
            workspace = _box(root, "dept-marketing-growth", LEGACY_IDENTITY)
            identity = workspace / "IDENTITY.md"
            before = identity.read_bytes()
            code, out = _run(root, "--check")
            self.assertEqual(code, 1)
            self.assertIn("OLD-CHAIN", out)
            self.assertEqual(identity.read_bytes(), before, "--check changed bytes")

    def test_u4_custom_head_reported_never_changed(self):
        with TempDir() as root:
            workspace = root / "departments" / "bugs"
            _write(workspace / "IDENTITY.md", LEGACY_IDENTITY)
            for name in ("AGENTS.md", "TOOLS.md", "USER.md"):
                _write(workspace / name, SHARED)
            _write(root / "state.json", json.dumps(
                {"company": {"agentNames": {}}, "departments": [],
                 "customDepartments": [{"slug": "bugs", "name": "Bugs"}]}))
            _write(root / "openclaw.json", json.dumps(_config({"dept-bugs": workspace})))
            before = (workspace / "IDENTITY.md").read_bytes()
            _run(root, "--apply")
            self.assertEqual((workspace / "IDENTITY.md").read_bytes(), before,
                             "a custom department's file is never edited by the chain fix")

    def test_u4_the_operator_rescue_desk_is_reported_never_written(self):
        """The spec's never-touch list names dept-rescue-rangers. The planner
        KEEPS it, so a roster-only write rule would rewrite it (measured on the
        operator Mac: mode=APPLY before the fix). The chain rewrite must refuse
        it by id and by folder, and still report what it found."""
        with TempDir() as root:
            desk = root / "departments" / "quality-reliability" / "rescue-rangers"
            _write(desk / "IDENTITY.md", LEGACY_IDENTITY)
            for name in ("AGENTS.md", "TOOLS.md", "USER.md"):
                _write(desk / name, SHARED)
            _write(root / "state.json", json.dumps({"company": {"agentNames": {}},
                                                    "departments": []}))
            _write(root / "openclaw.json",
                   json.dumps(_config({"dept-rescue-rangers": desk})))
            before = (desk / "IDENTITY.md").read_bytes()
            _run(root, "--apply")
            self.assertEqual((desk / "IDENTITY.md").read_bytes(), before,
                             "the operator rescue desk is never written")
            code, out = _run(root, "--check")
            self.assertIn("mode=REPORT", out)
            self.assertNotIn("mode=APPLY", out)

    def test_u5_rollback_restores_byte_for_byte(self):
        with TempDir() as root:
            workspace = _box(root, "dept-marketing-growth", LEGACY_IDENTITY)
            identity = workspace / "IDENTITY.md"
            before = identity.read_bytes()
            _run(root, "--apply")
            self.assertNotEqual(identity.read_bytes(), before)
            code, _out = _run(root, "--rollback")
            self.assertEqual(code, 0)
            self.assertEqual(identity.read_bytes(), before,
                             "every edited byte is restored")
            receipt = json.loads((root / files.RECEIPT_NAME).read_text(encoding="utf-8"))
            self.assertTrue(receipt.get("chain"), "the chain edits are in the receipt")

    def test_u6_role_card(self):
        ok, notes = files.role_card_says_ceo()
        self.assertTrue(ok, notes)

    def test_u7_ceo_block_names_the_two_tools(self):
        ok, missing = files.ceo_block_status()
        self.assertTrue(ok, "missing from CEO block: %s" % missing)

    def test_u7b_check_says_whether_the_block_is_on_the_ceo_soul(self):
        """ROW A8: "the CEO block was never written" is measurable on any box."""
        with TempDir() as root:
            workspace = _box(root, "dept-marketing-growth", LEGACY_IDENTITY)
            ceo_ws = root / "ceo"
            ceo_ws.mkdir()
            for name in ("AGENTS.md", "TOOLS.md", "USER.md"):
                _write(ceo_ws / name, SHARED)
            _write(ceo_ws / "SOUL.md", "# CEO\n\nMy own words.\n")
            config = json.loads((root / "openclaw.json").read_text())
            config["agents"]["entries"]["main"] = {"workspace": str(ceo_ws)}
            _write(root / "openclaw.json", json.dumps(config))
            code, out = _run(root, "--check")
            self.assertIn("CEO-BLOCK-ON-BOX not-written", out)
            block = files._templates().render_ceo_soul_block("Grow.", "7:30 AM Eastern")
            _write(ceo_ws / "SOUL.md", "# CEO\n\n" + block)
            code, out = _run(root, "--check")
            self.assertIn("CEO-BLOCK-ON-BOX written", out)


if __name__ == "__main__":
    unittest.main(verbosity=2)
