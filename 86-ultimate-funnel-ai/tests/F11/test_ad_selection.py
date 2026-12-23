"""F11-A1: Skill 48's PICK-10 capture binds the owner's pick to the current S1 overlays,
ranks by fit, lets the owner swap from the full set, and blocks any generation charge
before the selection and budget conditions hold."""
import json
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import f11_kit  # noqa: E402
from ad_run_ledger import init as ledger_init, load as ledger_load, record as ledger_record  # noqa: E402

ad_selection = f11_kit.ad_selection
BASE = f11_kit.BASE_OVERLAYS
PICKS = "PICK: 1,3,5,7,9,11,13,15,17,19"


class TestCapture(unittest.TestCase):
    def test_capture_writes_a_bound_receipt_and_a_second_reply_replaces_it(self):
        run_dir = f11_kit.fresh_run_dir(self)
        ok, message, picks = ad_selection.capture(run_dir, PICKS, ad_set_id="ads-1", ad_set_revision=1)
        self.assertTrue(ok, message)
        self.assertEqual([1, 3, 5, 7, 9, 11, 13, 15, 17, 19], picks)
        self.assertIn("Confirm these are the ten", message)
        receipt = json.loads((run_dir / "working" / "s1-selection.json").read_text())
        self.assertEqual(picks, receipt["selection"])
        self.assertEqual(70, receipt["overlay_count"])
        self.assertEqual([f"creative-{p}" for p in picks], receipt["selected_ids"])
        self.assertEqual([{"creative_id": f"creative-{p}", "overlay_index": p,
                           "overlay": f11_kit.OVERLAYS[p - 1]} for p in picks],
                         receipt["selected_overlays"])
        self.assertEqual("owner_pick10", receipt["source"])
        self.assertEqual(PICKS, receipt["human_reply"])
        self.assertEqual(1, receipt["revision"])
        self.assertEqual("ads-1", receipt["ad_set_id"])
        self.assertEqual(1, receipt["ad_set_revision"])
        self.assertEqual(len(receipt["overlays_sha256"]), 64)
        self.assertEqual(len(receipt["s1_receipt_sha256"]), 64)
        self.assertEqual([], ad_selection.selection_problems(run_dir))

        second = "PICK: 2,4,6,8,10,12,14,16,18,20"
        ok, message, picks2 = ad_selection.capture(run_dir, second)
        self.assertTrue(ok, message)
        self.assertEqual([2, 4, 6, 8, 10, 12, 14, 16, 18, 20], picks2)
        replaced = json.loads((run_dir / "working" / "s1-selection.json").read_text())
        self.assertEqual(picks2, replaced["selection"])
        self.assertEqual([f"creative-{p}" for p in picks2], replaced["selected_ids"])
        self.assertEqual(2, replaced["revision"], "a second reply replaces the first, never adds")
        self.assertEqual(second, replaced["human_reply"])

    def test_duplicates_out_of_range_and_wrong_count_are_refused_and_nothing_is_written(self):
        run_dir = f11_kit.fresh_run_dir(self)
        for reply, needle in (("PICK: 1,1,2,3,4,5,6,7,8,9", "distinct"),
                              ("PICK: 1,2,3,4,5,6,7,8,9,71", "Out of range"),
                              ("PICK: 0,1,2,3,4,5,6,7,8,9", "Out of range"),
                              ("PICK: 1,2,3,4,5,6,7,8,9", "exactly")):
            ok, message, _ = ad_selection.capture(run_dir, reply)
            self.assertFalse(ok, reply)
            self.assertIn(needle, message, reply)
            self.assertFalse((run_dir / "working" / "s1-selection.json").exists(), reply)

    def test_capture_needs_the_existing_s1_overlays_and_an_agreeing_count(self):
        empty = f11_kit.fresh_run_dir(self, lines=[])
        ok, message, _ = ad_selection.capture(empty, PICKS)
        self.assertFalse(ok)
        self.assertFalse((empty / "working" / "s1-selection.json").exists())
        (empty / "working" / "s1-overlays.md").unlink()
        ok, message, _ = ad_selection.capture(empty, PICKS)
        self.assertFalse(ok)

        wrong = f11_kit.fresh_run_dir(self, overlay_count=69)
        ok, message, _ = ad_selection.capture(wrong, PICKS)
        self.assertFalse(ok)
        self.assertIn("69", message)
        self.assertFalse((wrong / "working" / "s1-selection.json").exists())

        no_receipt = f11_kit.fresh_run_dir(self, with_receipt=False)
        ok, message, _ = ad_selection.capture(no_receipt, PICKS)
        self.assertTrue(ok, message)
        receipt = json.loads((no_receipt / "working" / "s1-selection.json").read_text())
        self.assertIsNone(receipt["s1_receipt_sha256"])
        f11_kit.write_overlays(no_receipt)
        self.assertTrue(any("S1 receipt changed" in p for p in ad_selection.selection_problems(no_receipt)))
        ok, message, _ = ad_selection.capture(no_receipt, PICKS)
        self.assertTrue(ok, message)
        self.assertEqual([], ad_selection.selection_problems(no_receipt))


class TestRecommend(unittest.TestCase):
    def test_ranks_by_fit_presents_ten_keeps_the_full_set_and_writes_nothing(self):
        run_dir = f11_kit.fresh_run_dir(self)
        answer, problem = ad_selection.recommend(run_dir, goal="Registrations",
                                                 offer="Evening class Register Attended")
        self.assertIsNone(problem)
        self.assertEqual(70, answer["overlay_count"])
        self.assertEqual(10, len(answer["recommended"]))
        self.assertEqual(70, len(answer["all"]))
        self.assertEqual(BASE[0], answer["recommended"][0]["overlay"])
        self.assertGreater(answer["recommended"][0]["score"], answer["all"][-1]["score"])
        self.assertEqual(sorted(row["overlay_index"] for row in answer["all"]), list(range(1, 71)))
        for row in answer["recommended"]:
            self.assertTrue(row["fit"])
        self.assertFalse((run_dir / "working" / "s1-selection.json").exists(),
                         "a recommendation is never written as a selection")
        swapped = "PICK: 1,2,3,4,5,6,7,8,9,70"
        ok, message, picks = ad_selection.capture(run_dir, swapped)
        self.assertTrue(ok, message + " (the owner may swap any pick for a line from the full set)")
        self.assertIn(70, picks)


class TestGenerationGate(unittest.TestCase):
    def charge(self, run_dir):
        """The smallest paid-generation call: the gate must pass before the ledger is touched."""
        ad_selection.assert_generation_ready(run_dir)
        return ledger_record(run_dir, "image", "img-1", 0.05, {"kie_task_id": "real-task-1"})

    def test_no_generation_charge_before_the_selection_and_budget_conditions(self):
        run_dir = f11_kit.fresh_run_dir(self)
        ledger_init(run_dir, "fbad-f11-001", 5.0)
        with self.assertRaises(ad_selection.GenerationBlocked):
            self.charge(run_dir)
        self.assertEqual([], ledger_load(run_dir)["events"])
        answer = ad_selection.generation_ready(run_dir)
        self.assertFalse(answer["allowed"])
        self.assertTrue(any(item.startswith("PICK-10 selection:") for item in answer["missing"]))
        self.assertTrue(any(item.startswith("budget:") for item in answer["missing"]))

        ok, message, _ = ad_selection.capture(run_dir, PICKS)
        self.assertTrue(ok, message)
        with self.assertRaises(ad_selection.GenerationBlocked):
            self.charge(run_dir)
        self.assertEqual([], ledger_load(run_dir)["events"], "no budget yet: still nothing charged")

        for fields in ({"cost_estimate_approved": False},
                       {"estimated_cost_usd": 99.0, "money_ceiling_usd": 5.0}):
            f11_kit.write_job_manifest(run_dir, **fields)
            with self.assertRaises(ad_selection.GenerationBlocked, msg=str(fields)):
                self.charge(run_dir)
            self.assertEqual([], ledger_load(run_dir)["events"], fields)

        f11_kit.write_job_manifest(run_dir)
        self.assertTrue(ad_selection.assert_generation_ready(run_dir)["allowed"])
        self.charge(run_dir)
        self.assertEqual(1, len(ledger_load(run_dir)["events"]))
        self.assertEqual(0.05, ledger_load(run_dir)["spent_usd"])

    def test_a_stale_or_absent_selection_blocks_generation(self):
        run_dir = f11_kit.fresh_run_dir(self)
        f11_kit.write_job_manifest(run_dir)
        self.assertFalse(ad_selection.generation_ready(run_dir)["allowed"])
        ok, message, _ = ad_selection.capture(run_dir, PICKS)
        self.assertTrue(ok, message)
        self.assertTrue(ad_selection.generation_ready(run_dir)["allowed"])
        changed = list(f11_kit.OVERLAYS)
        changed[0] = "Save tonight for the evening class"
        f11_kit.write_overlays(run_dir, changed)
        problems = ad_selection.selection_problems(run_dir)
        self.assertTrue(any("changed after the owner picked" in p for p in problems), problems)
        self.assertFalse(ad_selection.generation_ready(run_dir)["allowed"])
        ok, message, _ = ad_selection.capture(run_dir, PICKS)
        self.assertTrue(ok, message)
        self.assertTrue(ad_selection.generation_ready(run_dir)["allowed"])

    def test_a_missing_job_manifest_is_a_budget_condition(self):
        run_dir = f11_kit.fresh_run_dir(self)
        ok, message, _ = ad_selection.capture(run_dir, PICKS)
        self.assertTrue(ok, message)
        answer = ad_selection.generation_ready(run_dir)
        self.assertFalse(answer["allowed"])
        self.assertEqual(1, len(answer["missing"]))
        self.assertIn("job-manifest", answer["missing"][0])

    def test_a_reply_that_disagrees_with_the_recorded_selection_blocks_generation(self):
        run_dir = f11_kit.fresh_run_dir(self)
        f11_kit.write_job_manifest(run_dir)
        ok, message, _ = ad_selection.capture(run_dir, PICKS)
        self.assertTrue(ok, message)
        self.assertTrue(ad_selection.generation_ready(run_dir)["allowed"])
        path = run_dir / "working" / "s1-selection.json"
        receipt = json.loads(path.read_text(encoding="utf-8"))
        for reply in ("PICK: 70,69,68,67,66,65,64,63,62,61",
                      "PICK: 1,3,5,7,9,11,13,15,17"):
            path.write_text(json.dumps({**receipt, "human_reply": reply}), encoding="utf-8")
            problems = ad_selection.selection_problems(run_dir)
            self.assertTrue(any("human PICK-10 reply" in item for item in problems), problems)
            self.assertFalse(ad_selection.generation_ready(run_dir)["allowed"], reply)
            with self.assertRaises(ad_selection.GenerationBlocked):
                ad_selection.assert_generation_ready(run_dir)

        dup = f11_kit.fresh_run_dir(self)
        ok, message, picks = ad_selection.capture(dup, "PICK: 1,1,3,5,7,9,11,13,15,17,19")
        self.assertTrue(ok, message)
        self.assertEqual([1, 3, 5, 7, 9, 11, 13, 15, 17, 19], picks)
        self.assertEqual([], ad_selection.selection_problems(dup))


class TestCli(unittest.TestCase):
    def test_the_command_line_recommends_captures_and_checks_generation(self):
        run_dir = f11_kit.fresh_run_dir(self)
        script = str(Path(ad_selection.__file__).resolve())

        def run(*args):
            return subprocess.run([sys.executable, script, "--run-dir", str(run_dir), *args],
                                  capture_output=True, text=True)

        rec = run("--recommend", "--goal", "Registrations", "--offer", "Evening class")
        self.assertEqual(0, rec.returncode, rec.stderr)
        self.assertIn("Recommended top 10 of 70 overlays", rec.stdout)
        self.assertIn(BASE[0], rec.stdout)
        self.assertEqual(2, run("--check-generation").returncode)
        bad = run("--reply", "PICK: 1,2,3")
        self.assertEqual(2, bad.returncode)
        self.assertFalse((run_dir / "working" / "s1-selection.json").exists())
        cap = run("--reply", PICKS, "--ad-set-id", "ads-1", "--ad-set-revision", "1")
        self.assertEqual(0, cap.returncode, cap.stderr)
        self.assertTrue((run_dir / "working" / "s1-selection.json").exists())
        self.assertEqual(2, run("--check-generation").returncode)
        f11_kit.write_job_manifest(run_dir)
        check = run("--check-generation")
        self.assertEqual(0, check.returncode, check.stderr)
        self.assertIn('"allowed": true', check.stdout)


if __name__ == "__main__":
    unittest.main()
