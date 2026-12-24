"""F13-A1: trace the single billing path through the older helpers (Skills 45, 66 and 74)."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from ufa.adapters.graphics import billing, graphics  # noqa: E402
import support  # noqa: E402

HELPERS_DIR = Path(__file__).resolve().parents[2] / "ufa" / "adapters" / "graphics"


def called_from(fake):
    pairs = []
    for entry in fake.log:
        if entry["skill"] == 74:
            pairs.append((74, entry["command"]))
        elif entry["skill"] == 45:
            pairs.append((45, "prompt-band"))
        elif entry["skill"] == 66:
            pairs.append((66, "select"))
    return pairs


class TestSingleBillingPath(unittest.TestCase):
    """F13-A1"""

    def test_a_full_order_and_collect_call_one_charging_helper_once(self):
        built = support.World("works", seed=False)
        self.addCleanup(built.close)
        made = built.module.handle(support.ask())
        self.assertEqual("done", made["state"], made["message"])
        task_id = made["details"]["task_id"]
        collected = built.module.handle(support.ask("picture.collect", command_id="command-2", request_key="request-2",
                                                    inputs={"task_id": task_id}))
        self.assertEqual("done", collected["state"], collected["message"])
        trace = billing.trace_billing_path(built.host, called=called_from(built.fake))
        rows = {row["skill"]: row for row in trace["helpers"]}
        # The three older helpers are installed; only Skill 74 reaches createTask.
        self.assertEqual({45, 66, 74}, set(rows))
        self.assertTrue(all(row["installed"] for row in rows.values()))
        self.assertEqual(["scripts/kie_live_adapter.py"], trace["charging_helpers"])
        self.assertFalse(rows[45]["reaches_create_task"])
        self.assertFalse(rows[66]["reaches_create_task"])
        self.assertTrue(rows[74]["reaches_create_task"])
        # Skill 74 has two submitting commands in its own file; this operator calls submit only, never run.
        self.assertEqual(["run", "submit"], rows[74]["submitting_commands"])
        self.assertEqual([(66, "select"), (74, "prompt-budget"), (45, "prompt-band"), (74, "price"),
                          (74, "submit"), (74, "wait"), (74, "save")], called_from(built.fake))
        self.assertEqual(["price", "prompt-budget", "save", "submit", "wait"], trace["commands_called"])
        self.assertEqual(["submit"], trace["billing_commands_called"])
        self.assertEqual([], trace["forbidden_commands_called"])
        self.assertEqual(1, len(support.calls(built.fake, 74, "submit")))
        self.assertEqual(1, len(support.calls(built.fake, 45, "prompt-band")))
        self.assertEqual(1, len(support.calls(built.fake, 66, "select")))

    def test_the_only_doors_to_a_second_charge_are_closed(self):
        built = support.World("works")
        self.addCleanup(built.close)
        self.assertEqual("submit", billing.ONE_CHARGE_COMMAND)
        self.assertIn("run", billing.FORBIDDEN_COMMANDS)
        self.assertNotIn("run", billing.READ_ONLY_COMMANDS)
        for command in ("run", "createTask", "anything"):
            with self.assertRaises(billing.SkillError) as caught:
                billing.skill74(built.host, command)
            self.assertEqual("command_forbidden", caught.exception.code)

    def test_the_older_helper_files_show_one_billing_path(self):
        built = support.World("works")
        self.addCleanup(built.close)
        texts = {}
        for skill, relative in ((45, "scripts/diu_validator.py"), (66, "scripts/select_image_model.py"),
                                (74, "scripts/kie_live_adapter.py")):
            texts[skill] = Path(billing.skill_script(built.host, skill, relative)).read_text(encoding="utf-8")
        self.assertNotIn("createTask", texts[45])
        self.assertNotIn("createTask", texts[66])
        self.assertIn("/api/v1/jobs/createTask", texts[74])
        # Skill 74's submit and run are the only CLI paths to cmd_submit/cmd_run in its own dispatcher.
        self.assertEqual(["run", "submit"], billing._submitting_commands(texts[74]))
        self.assertIn("def cmd_submit", texts[74])
        self.assertIn("def _submit", texts[74])
        self.assertIn("def _dispatch", texts[74])
        # This adapter routes every paid call through Skill 74's submit and touches no other billed helper.
        own = "\n".join(p.read_text(encoding="utf-8") for p in sorted(HELPERS_DIR.glob("*.py")))
        for forbidden in ("ad_director", "ad_recovery", "ad_run_ledger", "kie-slide-submitter",
                          "agnes", "import subprocess", "import urllib", "urllib.request"):
            self.assertNotIn(forbidden, own, forbidden)
        self.assertNotIn("run_child", HELPERS_DIR.joinpath("graphics.py").read_text(encoding="utf-8"))

    def test_trace_reports_missing_helpers_without_pretending(self):
        built = support.World("works")
        self.addCleanup(built.close)
        built.host.skills = {}
        trace = billing.trace_billing_path(built.host, called=())
        self.assertEqual([], trace["charging_helpers"])
        self.assertTrue(all(not row["installed"] for row in trace["helpers"]))

    def test_the_older_prompt_requirement_is_the_one_skill48_states(self):
        text = (support.ROOT / "48-facebook-ad-generator" / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("3,500–18,000 chars", text)
        self.assertEqual((3500, 18000), (graphics.OLD_PROMPT_MIN, graphics.OLD_PROMPT_MAX))


if __name__ == "__main__":
    unittest.main()
