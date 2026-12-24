"""The guard pair that makes GitHub run the design system's tests (spec row D01-A8).

The guard script runs here on a small stand-in tree, so what is proven is which folders
it runs and that a failing test in any of them fails it."""

import importlib.util
import json
import os
import subprocess
import tempfile
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), *[".."] * 5))
NAME = "skill71-design-system-tests"
PAIR = os.path.join(ROOT, "scripts", "ci", "fast-guards.d", NAME)
SCRIPT = PAIR + ".sh"
DESIGN = "shared-utils/signature_launch/design/"
SKILL = "71-blackceo-signature-page/"
PASSING = "def test_it():\n    assert True\n"
FAILING = "def test_it():\n    assert False\n"
HAS_PACKAGES = all(importlib.util.find_spec(m) for m in ("pytest", "PIL", "jsonschema"))


@unittest.skipUnless(os.path.isfile(SCRIPT), "this tree has no guard pair (the 999 copy)")
class GuardPair(unittest.TestCase):
    def test_it_is_in_the_existing_suite_and_fires_on_the_design_files(self):
        with open(PAIR + ".json", "r", encoding="utf-8") as handle:
            entry = json.load(handle)
        self.assertEqual((entry["name"], entry["script"], entry["suite"], entry["python311"]),
                         (NAME, "scripts/ci/fast-guards.d/%s.sh" % NAME, "node-skills", True))
        self.assertEqual(set(entry["events"]), {"pull_request", "push"})
        for event in entry["events"].values():
            self.assertIsNone(event["branches"])
            self.assertLessEqual({DESIGN + "**", SKILL + "**"}, set(event["paths"]))

    def run_guard(self, files):
        with tempfile.TemporaryDirectory() as tree:
            for path, text in files.items():
                full = os.path.join(tree, path)
                os.makedirs(os.path.dirname(full), exist_ok=True)
                with open(full, "w", encoding="utf-8") as handle:
                    handle.write(text)
            done = subprocess.run(["bash", SCRIPT], env=dict(os.environ, GITHUB_WORKSPACE=tree),
                                  capture_output=True, text=True, timeout=120)
            return done.returncode, done.stdout + done.stderr

    # Three folders with the same file name; only the first is a Python package.
    TREE = {DESIGN + "tokens/tests/__init__.py": "", DESIGN + "tokens/tests/test_same.py": PASSING,
            DESIGN + "motion/tests/test_same.py": PASSING, DESIGN + "tests/test_same.py": PASSING,
            SKILL + "scripts/web_images.py": "", SKILL + "tests/test_web_images.py": PASSING}

    @unittest.skipUnless(HAS_PACKAGES, "pytest, Pillow and jsonschema are needed to run the guard offline")
    def test_it_runs_every_design_folder_and_the_skill_71_tests(self):
        code, out = self.run_guard(self.TREE)
        self.assertEqual(code, 0, out)
        for line in ("folder: " + DESIGN + "tokens/tests", "folder: " + DESIGN + "motion/tests",
                     "folder: " + DESIGN + "tests", "test: test_web_images.py",
                     "not in the tree yet: test_visual_check.py"):
            self.assertIn("--- " + line + "\n", out)
        self.assertEqual(out.count("1 passed"), 4, out)

    @unittest.skipUnless(HAS_PACKAGES, "pytest, Pillow and jsonschema are needed to run the guard offline")
    def test_a_failure_anywhere_fails_the_guard(self):
        for path in (DESIGN + "motion/tests/test_same.py", SKILL + "tests/test_web_images.py"):
            code, out = self.run_guard(dict(self.TREE, **{path: FAILING}))
            self.assertNotEqual(code, 0, out)
            self.assertIn("::error::fast-guards " + NAME, out)

    @unittest.skipUnless(HAS_PACKAGES, "pytest, Pillow and jsonschema are needed to run the guard offline")
    def test_nothing_to_run_or_a_script_without_its_test_is_never_a_pass(self):
        self.assertNotEqual(self.run_guard({DESIGN + "design.css": ""})[0], 0)
        self.assertNotEqual(self.run_guard(dict(self.TREE, **{DESIGN + "tests/test_same.py": ""}))[0], 0)
        self.assertNotEqual(self.run_guard(dict(self.TREE, **{SKILL + "scripts/visual_check.py": ""}))[0], 0)


if __name__ == "__main__":
    unittest.main()
