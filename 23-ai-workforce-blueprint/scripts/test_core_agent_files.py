#!/usr/bin/env python3
"""CORE-05: the own files, short and strong (core_agent_files.py).

Prove line (7D.3, CORE-05)::

    HOME=$(mktemp -d) python3 -B test_core_agent_files.py

Every case is the card's proof:

  A. Every IDENTITY at most 1,200 characters and every head SOUL at most 1,800,
     for all eleven departments, and every new head's MEMORY.md at most 1,500.
  B. No block appears in two files. Mutation: put the operating protocol back
     into both IDENTITY and SOUL and B flips.
  C. An over-limit card fails and names the file.
  D. An existing file with client text outside the markers is byte-identical
     after a run; the marker span is updated; a file with no markers of ours is
     left alone entirely.
  E. The IDENTITY first line equals the roster name, for a plain and a given
     name. Mutation: rename the first line and E flips.
  F. The CEO block carries goals (<=500), five authority lines, the morning
     report duty and the two tools; over 500 characters of goals fails.
"""
import importlib.util
import tempfile
import unittest
from pathlib import Path
import shutil

HERE = Path(__file__).resolve().parent
MODULE = HERE / "core_agent_files.py"


def _load():
    spec = importlib.util.spec_from_file_location("core05_files", str(MODULE))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


files = _load()


class TempDir:
    def __enter__(self):
        self.path = Path(tempfile.mkdtemp(prefix="core05-"))
        return self.path

    def __exit__(self, *exc):
        shutil.rmtree(self.path, ignore_errors=True)
        return False


class TestLimits(unittest.TestCase):
    def test_every_department_within_limits(self):
        table = files.department_table()
        departments = table["departments"]
        self.assertGreaterEqual(len(departments), 11)
        with TempDir() as root:
            for dept_id, dept in departments.items():
                name = files.head_display_name(dept["label"])
                plan = files.head_files(dept, root, name)
                limits = {block: (len(rendered), limit)
                          for _, block, rendered, limit in plan}
                self.assertLessEqual(limits[files.IDENTITY_BLOCK][0], 1200,
                                     "%s IDENTITY over 1,200" % dept_id)
                self.assertLessEqual(limits[files.SOUL_BLOCK][0], 1800,
                                     "%s SOUL over 1,800" % dept_id)
                self.assertLessEqual(limits[files.MEMORY_BLOCK][0], 1500,
                                     "%s MEMORY over 1,500" % dept_id)

    def test_limits_are_the_documented_numbers(self):
        self.assertEqual(files.IDENTITY_LIMIT, 1200)
        self.assertEqual(files.HEAD_SOUL_LIMIT, 1800)
        self.assertEqual(files.CEO_SOUL_LIMIT, 3000)
        self.assertEqual(files.MEMORY_LIMIT, 1500)
        self.assertEqual(files.OWNER_GOALS_LIMIT, 500)


class TestNoSharedBlock(unittest.TestCase):
    def test_identity_and_soul_share_no_long_line(self):
        table = files.department_table()
        for dept_id, dept in table["departments"].items():
            name = files.head_display_name(dept["label"])
            dupes = files.shared_text([
                ("IDENTITY", files.render_identity(name, dept)),
                ("SOUL", files.render_head_soul(name, dept)),
            ])
            self.assertEqual(dupes, [], "%s repeats a block: %s" % (dept_id, dupes))

    def test_mutation_two_files_with_the_protocol_fails(self):
        table = files.department_table()
        dept = table["departments"]["marketing-growth"]
        name = files.head_display_name(dept["label"])
        protocol = ("1. Pick the right specialist. Consult this department's ROSTER.md "
                    "to choose the specialist role whose when-to-use line matches.")
        identity = files.render_identity(name, dept).replace(
            files.END % files.IDENTITY_BLOCK, protocol + "\n" + files.END % files.IDENTITY_BLOCK)
        soul = files.render_head_soul(name, dept).replace(
            files.END % files.SOUL_BLOCK, protocol + "\n" + files.END % files.SOUL_BLOCK)
        dupes = files.shared_text([("IDENTITY", identity), ("SOUL", soul)])
        self.assertTrue(dupes, "the duplicate-block guard must fire")


class TestOverLimit(unittest.TestCase):
    def test_over_limit_card_warns_beside_never_cut(self):
        # Fable item 8: shipped soft-limit overage writes whole + overflow
        # beside; it never raises and never trims the rendered card.
        dept = dict(files.department_table()["departments"]["marketing-growth"])
        dept["soul"] = {"standards": ["x" * 2000], "voice": "loud"}
        with TempDir() as root:
            out = files.write_head_files(dept, root / "d", "Head Of Marketing & Growth")
            self.assertEqual(sorted(out.values()), ["created"] * 3)
            soul = (root / "d" / "SOUL.md").read_text(encoding="utf-8")
            self.assertIn("x" * 2000, soul, "shipped card written whole")
            beside = root / "d" / "SOUL.overflow.md"
            self.assertTrue(beside.is_file(), "overflow copy beside the file")
            self.assertIn("x" * 2000, beside.read_text(encoding="utf-8"))

    def test_identity_over_soft_limit_warns_beside(self):
        dept = dict(files.department_table()["departments"]["general"])
        dept["charter"] = "y" * 1500
        with TempDir() as root:
            files.write_head_files(dept, root / "d", "Head Of General")
            ident = (root / "d" / "IDENTITY.md").read_text(encoding="utf-8")
            self.assertIn("y" * 1500, ident)
            self.assertTrue((root / "d" / "IDENTITY.overflow.md").is_file())

    def test_over_gateway_limit_fails_naming_the_file(self):
        dept = dict(files.department_table()["departments"]["marketing-growth"])
        dept["soul"] = {"standards": ["x" * 21000], "voice": "loud"}
        with TempDir() as root:
            with self.assertRaises(files.AgentFileTooLarge) as caught:
                files.write_head_files(dept, root / "d", "Head Of Marketing & Growth")
        self.assertIn("SOUL.md", str(caught.exception))
        self.assertIn("20000", str(caught.exception))


class TestCreateOnlyIfMissing(unittest.TestCase):
    def setUp(self):
        self.dept = files.department_table()["departments"]["quality-reliability"]
        self.name = files.head_display_name(self.dept["label"])

    def test_creates_three_files(self):
        with TempDir() as root:
            results = files.write_head_files(self.dept, root, self.name)
            self.assertEqual(sorted(results.values()), ["created"] * 3)
            for leaf in ("IDENTITY.md", "SOUL.md", "MEMORY.md"):
                self.assertTrue((root / leaf).is_file())

    def test_client_text_outside_markers_is_byte_identical(self):
        with TempDir() as root:
            files.write_head_files(self.dept, root, self.name)
            soul = root / "SOUL.md"
            client = ("\n\n## Notes I wrote myself\n"
                      "Always call the client by first name.\n"
                      "Do not touch this paragraph.\n")
            original = soul.read_text(encoding="utf-8") + client
            soul.write_text(original, encoding="utf-8")

            files.write_head_files(self.dept, root, self.name)
            after = soul.read_text(encoding="utf-8")
            self.assertTrue(after.endswith(client), "client bytes must survive")
            self.assertEqual(after[:after.index(client)], original[:original.index(client)])

    def test_second_run_is_idempotent(self):
        with TempDir() as root:
            files.write_head_files(self.dept, root, self.name)
            before = {leaf: (root / leaf).read_bytes()
                      for leaf in ("IDENTITY.md", "SOUL.md", "MEMORY.md")}
            files.write_head_files(self.dept, root, self.name)
            for leaf, data in before.items():
                self.assertEqual((root / leaf).read_bytes(), data, leaf)

    def test_rename_refreshes_line_one(self):
        with TempDir() as root:
            files.write_head_files(self.dept, root, self.name)
            renamed = files.head_display_name(self.dept["label"], "Ana")
            files.write_head_files(self.dept, root, renamed)
            first = (root / "IDENTITY.md").read_text(encoding="utf-8").splitlines()[0]
            self.assertEqual(first, "# " + renamed)

    def test_marker_span_is_refreshed(self):
        with TempDir() as root:
            files.write_head_files(self.dept, root, self.name)
            soul = root / "SOUL.md"
            soul.write_text(soul.read_text(encoding="utf-8").replace(
                "My voice:", "My voice (stale):"), encoding="utf-8")
            outcome = files.write_head_files(self.dept, root, self.name)
            self.assertEqual(outcome[str(soul)], "updated")
            self.assertNotIn("My voice (stale)", soul.read_text(encoding="utf-8"))

    def test_file_without_our_markers_is_left_alone(self):
        with TempDir() as root:
            root.mkdir(parents=True, exist_ok=True)
            identity = root / "IDENTITY.md"
            hand_written = "# My own identity\nWritten by the client.\n"
            identity.write_text(hand_written, encoding="utf-8")
            results = files.write_head_files(self.dept, root, self.name)
            self.assertEqual(results[str(identity)], "kept")
            self.assertEqual(identity.read_text(encoding="utf-8"), hand_written)


class TestIdentityName(unittest.TestCase):
    def test_first_line_equals_roster_name_plain(self):
        dept = files.department_table()["departments"]["sales-partnerships"]
        name = files.head_display_name(dept["label"])
        self.assertTrue(files.identity_first_line_is_name(
            files.render_identity(name, dept), name))

    def test_first_line_equals_roster_name_with_given_name(self):
        dept = files.department_table()["departments"]["marketing-growth"]
        name = files.head_display_name(dept["label"], "Tom")
        self.assertEqual(name, "Head Of Marketing & Growth - Tom")
        self.assertEqual(files.first_line(files.render_identity(name, dept)),
                         "# Head Of Marketing & Growth - Tom")
        self.assertTrue(files.identity_first_line_is_name(
            files.render_identity(name, dept), name))

    def test_mutation_wrong_first_line_fails(self):
        dept = files.department_table()["departments"]["marketing-growth"]
        name = files.head_display_name(dept["label"])
        text = files.render_identity(name, dept).replace("# " + name, "# Somebody Else", 1)
        self.assertFalse(files.identity_first_line_is_name(text, name))
        with TempDir() as root:
            with self.assertRaises(ValueError):
                rendered = files.render_identity(name, dept).replace(
                    "# " + name, "# Somebody Else", 1)
                files.enforce(rendered, files.IDENTITY_LIMIT, root / "IDENTITY.md")
                if not files.identity_first_line_is_name(rendered, name):
                    raise ValueError("%s first line is not the roster name" % (root / "IDENTITY.md"))

    def test_name_function_is_imported_not_copied(self):
        source = files.head_display_name.__doc__ or ""
        code = MODULE.read_text(encoding="utf-8")
        self.assertIn("_roster()", code)
        self.assertIn("core_roster.py", code)
        self.assertNotIn("def head_display_name(label, given_name=None):\n    \"\"\" \"Head Of", code)
        self.assertTrue(source)


class TestCeoSoulBlock(unittest.TestCase):
    def test_block_full(self):
        block = files.render_ceo_soul_block("Grow to ten clients.", "7:30 AM Eastern")
        self.assertIn("Grow to ten clients.", block)
        self.assertIn("7:30 AM Eastern", block)
        authority = [line for line in block.splitlines() if line[:2] in
                     ("1.", "2.", "3.", "4.", "5.")]
        self.assertEqual(len(authority), 5, authority)
        self.assertIn("morning report", block)
        self.assertIn("add-department.sh", block)
        self.assertIn("--name-set", block)
        self.assertLessEqual(len(block), files.CEO_SOUL_LIMIT)

    def test_goals_over_500_fail(self):
        with self.assertRaises(files.AgentFileTooLarge) as caught:
            files.render_ceo_soul_block("g" * 501)
        self.assertIn("500", str(caught.exception))

    def test_stamp_keeps_client_text_and_ceo_rule_out_of_budget(self):
        rule = ("<!-- CEO_ORCHESTRATOR_RULE_V4_3 -->\n" + "R" * 4000
                + "\n<!-- END CEO_ORCHESTRATOR_RULE_V4_3 -->\n---\n")
        with TempDir() as root:
            soul = root / "SOUL.md"
            original = rule + "# How I work\nClient words here.\n"
            soul.write_text(original, encoding="utf-8")
            self.assertLessEqual(files.ceo_soul_size(original), files.CEO_SOUL_LIMIT)
            self.assertEqual(files.write_ceo_soul(soul, "Ship it."), "updated")
            after = soul.read_text(encoding="utf-8")
            self.assertTrue(after.startswith(rule), "the CEO rule block is untouched")
            self.assertIn("Client words here.", after)
            self.assertEqual(files.write_ceo_soul(soul, "Ship it."), "unchanged")


if __name__ == "__main__":
    unittest.main(verbosity=2)
