"""F13-A1/A2: the adapter is wired to the real Skill 66 selector and real Skill 45 prompt-band gate,
and the request it freezes is the one submitted once in active mode."""
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from ufa.adapters.graphics import billing, graphics  # noqa: E402
import support  # noqa: E402


class TestRealHelperWiring(unittest.TestCase):
    """F13-A1"""

    def test_the_skill_entry_points_exist_in_the_repository(self):
        for skill, relative in ((45, "scripts/diu_validator.py"), (66, "scripts/select_image_model.py"),
                                (74, "scripts/kie_live_adapter.py")):
            helper = support.ROOT / {45: "45-design-intelligence-library", 66: "66-kie-image",
                                     74: "74-kie-live-adapter"}[skill] / relative
            self.assertTrue(helper.is_file(), helper)

    def test_real_skill66_and_real_skill45_accept_the_order_and_one_active_submit_is_frozen(self):
        fake = support.FakeChild("works", real=set(support.REAL_SCRIPTS))
        built = support.World("works", seed=False, fake=fake)
        self.addCleanup(built.close)
        result = built.module.handle(support.ask())
        self.assertEqual("done", result["state"], result["message"])
        self.assertEqual("task-1", result["details"]["task_id"])
        selectors = support.calls(fake, 66, "select")
        validators = support.calls(fake, 45, "prompt-band")
        self.assertEqual((1, 1), (len(selectors), len(validators)))
        job = built.store.find("client-a", "picture_job", run_id="run-a")[0]
        body = job["body"]
        self.assertEqual("gpt-image-2-6/sunburst-text-to-image", body["model_id"])
        prompt = support.compliant_prompt().strip()
        self.assertEqual(prompt, built.host.fetch_file("client-a", "run-a", f"pictures/{body['job_key']}/prompt.txt")
                         .decode("utf-8"))
        sent = json.loads(built.host.fetch_file("client-a", "run-a",
                                                f"pictures/{body['job_key']}/request.json").decode("utf-8"))
        self.assertEqual("gpt-image-2-6/sunburst-text-to-image", sent["model"])
        self.assertEqual(prompt, sent["input"]["prompt"])
        self.assertEqual(("1:1", "2K"), (sent["input"]["aspect_ratio"], sent["input"]["resolution"]))
        submits = support.calls(fake, 74, "submit")
        self.assertEqual(1, len(submits))
        argv = submits[0]["argv"]
        self.assertIn("--mode", argv)
        self.assertEqual("active", argv[argv.index("--mode") + 1])
        self.assertIn(f"pictures/{body['job_key']}/request.json", argv)
        self.assertEqual([], support.calls(fake, 74, "run"), "run would submit underneath and is never used")

    def test_the_billing_trace_runs_against_the_real_skill_folders(self):
        built = support.World("works", seed=False)
        self.addCleanup(built.close)
        trace = billing.trace_billing_path(built.host, called=[(45, "prompt-band"), (66, "select"),
                                                              (74, "prompt-budget"), (74, "price"),
                                                              (74, "submit")])
        self.assertEqual(["scripts/kie_live_adapter.py"], trace["charging_helpers"])
        self.assertEqual(["submit"], trace["billing_commands_called"])
        self.assertEqual([], trace["forbidden_commands_called"])
        row74 = next(r for r in trace["helpers"] if r["skill"] == 74)
        self.assertEqual(["run", "submit"], row74["submitting_commands"])


if __name__ == "__main__":
    unittest.main()
