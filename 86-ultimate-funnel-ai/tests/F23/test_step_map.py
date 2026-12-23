"""F23-A3: optional steps cannot create dead ends; the step map is stable and prior releases are kept."""
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import rig  # noqa: E402

from ufa.adapters.skill49 import steps as step_rules  # noqa: E402

SKILL49 = rig.REPO_ROOT / "49-signature-funnel"


class StepMapTest(unittest.TestCase):
    def test_the_step_map_is_read_from_skill49s_own_page_table(self):
        table = step_rules.load_step_map(SKILL49)
        self.assertEqual(table.order, step_rules.STEPS)
        expected = {
            "main": ("sales", "landing", 71, "landing_bridge.py", "landing"),
            "checkout": ("checkout", "checkout", 79, "checkout_wrapper.py", "checkout"),
            "upsell": ("upsell_1", "upsell_1", 80, "upsell_wrapper.py", "upsell_1"),
            "downsell": ("downsell_1", "downsell_1", 81, "downsell_wrapper.py", "downsell_1"),
            "upsell_2": ("upsell_2", "upsell_2", 80, "upsell_wrapper.py", "upsell_2"),
            "downsell_2": ("downsell_2", "downsell_1", 81, "downsell_wrapper.py --role-instance downsell_2", "downsell_2"),
            "thank_you": ("thank_you", "thank_you", 82, "translate_thank_you_result.py (after 71 shared_page_service)", "thank_you"),
        }
        for step, (page_type, role, skill, wrapper, adapter_key) in expected.items():
            row = table[step]
            self.assertEqual((row["page_type"], row["page_role"], row["skill"], row["wrapper"], row["adapter_key"]),
                             (page_type, role, skill, wrapper, adapter_key), step)
        self.assertEqual(step_rules.page_key_for("class", "main"), "class-main")
        self.assertEqual(step_rules.page_key_for("class", "thank_you"), "class-thanks")
        self.assertEqual(step_rules.page_key_for("class", "upsell_2"), "class-upsell-2")
        self.assertEqual(step_rules.page_key_for("class", "downsell_2"), "class-downsell-2")

    def test_the_three_five_seven_step_sets_and_main_thank_you_have_no_dead_end(self):
        structure = json.loads((SKILL49 / "structure" / "funnel_structure.json").read_text(encoding="utf-8"))
        for size in ("3", "5", "7"):
            steps = [next(s for s in step_rules.STEPS if step_rules.MATRIX_SLUG[s] == slug)
                     for slug in structure["funnel_matrix"][size]]
            self.assertEqual(step_rules.dead_ends(steps), [], size)
        self.assertEqual(step_rules.dead_ends(["main", "thank_you"]), [])

    def test_each_upsell_accepts_and_declines_and_every_path_ends_at_thank_you(self):
        graph = step_rules.graph_for(["thank_you", "downsell_2", "upsell_2", "downsell", "upsell", "checkout", "main"])
        self.assertEqual(graph["nodes"], list(step_rules.STEPS))
        edges = {(e["from"], e["on"]): e["to"] for e in graph["edges"]}
        self.assertEqual(edges[("main", "proceed")], "checkout")
        self.assertEqual(edges[("checkout", "proceed")], "upsell")
        self.assertEqual(edges[("upsell", "accept")], "upsell_2")
        self.assertEqual(edges[("upsell", "decline")], "downsell")
        self.assertEqual(edges[("downsell", "proceed")], "upsell_2")
        self.assertEqual(edges[("upsell_2", "accept")], "thank_you")
        self.assertEqual(edges[("upsell_2", "decline")], "downsell_2")
        self.assertEqual(edges[("downsell_2", "proceed")], "thank_you")

    def test_the_dead_end_reasons(self):
        cases = {
            ("main", "upsell"): "no thank_you page",
            ("upsell", "thank_you"): "no main page",
            ("main", "downsell", "thank_you"): "downsell is only the decline of upsell",
            ("main", "downsell_2", "thank_you"): "downsell_2 is only the decline of upsell_2",
            ("main", "upsell", "downsell_2", "thank_you"): "downsell_2 is only the decline of upsell_2",
        }
        for steps, wanted in cases.items():
            problems = step_rules.dead_ends(steps)
            self.assertTrue(problems, steps)
            self.assertTrue(any(wanted in p for p in problems), (steps, problems))

    def test_a_dead_end_set_is_refused_before_anything_is_built(self):
        for steps in (["main", "upsell"], ["upsell", "thank_you"], ["main", "downsell", "thank_you"]):
            with self.subTest(steps=steps):
                case = rig.Rig(self, steps=steps)
                result = case.handle()
                self.assertEqual(("refused", "invalid_input"), (result["state"], result["failure_code"]))
                self.assertIn("dead end", result["message"])
                self.assertEqual(case.host.children, [], "no builder or look script may run for a dead-end set")
                self.assertEqual(case.page_revisions(), [])
                self.assertEqual(case.page_sets(), [])


class StableMapAndReleasesTest(unittest.TestCase):
    def test_a_rebuild_keeps_the_same_page_keys_and_records_the_prior_release(self):
        case = rig.Rig(self, steps=["main", "thank_you"], look_plan={"*": "passed"})
        first = case.handle()
        self.assertEqual("done", first["state"], first["message"])
        self.assertTrue(first["details"]["finished"])
        self.assertEqual([("main", "class-main", 1), ("thank_you", "class-thanks", 1)],
                         [(s["step"], s["page_key"], s["revision"]) for s in first["details"]["steps"]])
        second = case.handle(command_id="command-2", request_key="request-2")
        self.assertEqual("done", second["state"], second["message"])
        self.assertEqual([("main", "class-main", 2), ("thank_you", "class-thanks", 2)],
                         [(s["step"], s["page_key"], s["revision"]) for s in second["details"]["steps"]])
        latest = case.page_sets()[-1]
        first_set = case.store.get(rig.CLIENT, "page_set", f"run-a:{case.set_key}", revision=1)
        self.assertEqual([1, 2], [first_set["revision"], latest["revision"]])
        body = latest["body"]
        self.assertEqual([("main", "class-main", 1), ("thank_you", "class-thanks", 1)],
                         [(s["step"], s["page_key"], s["revision"]) for s in body["prior_release"]["steps"]])
        self.assertEqual(1, body["prior_release"]["revision"])
        self.assertTrue(body["finished"])
        for page_key in ("class-main", "class-thanks"):
            latest = case.paper_revision(page_key)
            self.assertEqual(2, latest["revision"])
            self.assertEqual(1, latest["body"]["undo_point"])
            self.assertEqual(1, case.paper_revision(page_key, revision=1)["revision"], "the prior release stays")
            self.assertTrue(latest["body"]["look_receipt"]["status"] == "passed")
            self.assertFalse(latest["body"]["needs_look"])

    def test_each_step_page_revision_is_ready_for_the_f25_install_path(self):
        from ufa.core.contracts import records
        case = rig.Rig(self, steps=["main", "checkout", "thank_you"])
        result = case.handle()
        self.assertEqual("done", result["state"], result["message"])
        for item in result["details"]["steps"]:
            record_id = f"run-a:{item['page_key']}:A"
            stored = case.store.get(rig.CLIENT, "page_revision", record_id, revision=item["revision"])
            self.assertIsNotNone(stored, "F25's page.install reads the page_revision stored record by this id")
            body = records.check_shape("page_revision", stored["body"])
            self.assertEqual("A", body["version"])
            self.assertEqual({"main": "sales", "checkout": "checkout", "thank_you": "thank_you"}[item["step"]],
                             body["page_kind"])
            self.assertEqual(1, body["copy_revision"])
            for view in ("phone", "desktop"):
                self.assertIn(view, [p["view"] for p in body["pictures"]])
            self.assertTrue(body["html_file"].startswith("runs/client-a/run-a/"))
            self.assertTrue(body["look_receipt"]["file"].startswith("runs/client-a/run-a/"))
            self.assertTrue(body["look_receipt"]["status"] == "passed")


if __name__ == "__main__":
    unittest.main()
