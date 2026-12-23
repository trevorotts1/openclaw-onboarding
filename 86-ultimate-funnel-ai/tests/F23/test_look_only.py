"""F23-A4: every step page is scored by the look in its look-only mode before the set is offered;
design system 2 is asked of a wrapper that accepts it; a failing step is named and the set is not
called finished."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import rig  # noqa: E402

STEPS_7 = ["main", "checkout", "upsell", "downsell", "upsell_2", "downsell_2", "thank_you"]


class LookOnlyTest(unittest.TestCase):
    def test_every_step_page_of_a_set_is_looked_at_in_its_own_folder_before_offering(self):
        case = rig.Rig(self, steps=STEPS_7)
        result = case.handle()
        self.assertEqual("done", result["state"], result["message"])
        details = result["details"]
        self.assertTrue(details["finished"])
        self.assertEqual(7, len(details["steps"]))
        page_keys = [item["page_key"] for item in details["steps"]]
        self.assertEqual(["class-main", "class-checkout", "class-upsell", "class-downsell",
                          "class-upsell-2", "class-downsell-2", "class-thanks"], page_keys)
        for item in details["steps"]:
            receipt = item["look_receipt"]
            self.assertEqual(("passed", 1), (receipt["status"], receipt["round"]), item["step"])
            self.assertGreaterEqual(receipt["average"], 8.5)
            self.assertEqual([], receipt["failing_lines"])
            self.assertEqual([], receipt["automatic_fails"])
            self.assertTrue(receipt["file"].startswith("runs/client-a/run-a/page-set/class/"), receipt["file"])
            self.assertIn("-look.json", receipt["file"])
            self.assertTrue((Path(case.host.folder) / receipt["file"]).is_file(), "the kept look result is a real file")
        # one look folder per step page, each packet taken in look-only mode with both pictures
        self.assertEqual(page_keys, [key for key, _ in case.host.look_calls])
        for page_key, argv in case.host.look_calls:
            self.assertIn("packet", argv)
            self.assertIn("--look-only", argv)
            self.assertIn("full-390=render/full-390/390.png", argv)
            self.assertIn("full-1440=render/full-1440/1440.png", argv)
            self.assertIn("--builder-session", argv)
            self.assertTrue(str(case.look_dir(page_key)) in argv, argv)
            self.assertEqual(1, case.host.verify_count.get(page_key), page_key)
        # each look's reviewer is a session of its own, never the builder's session
        self.assertEqual(page_keys, [key for key, _ in case.host.reviewer_calls])
        self.assertEqual(7, len({session for _, session in case.host.reviewer_calls}))
        builder_session = "ufa-skill49-command-1"
        for _, session in case.host.reviewer_calls:
            self.assertNotEqual(builder_session, session)
        for worker in case.host.workers:
            self.assertEqual("reviewer", worker["role"])
            self.assertIn(builder_session, worker["instructions"])
            self.assertIn("--look-only", worker["instructions"])
        # each step page's phone and desktop pictures are kept for the page revision and the card
        for item in details["steps"]:
            body = case.paper_revision(item["page_key"])["body"]
            self.assertEqual(["phone", "desktop"], [p["view"] for p in body["pictures"]])

    def test_a_failing_step_is_named_and_the_set_is_not_called_finished(self):
        case = rig.Rig(self, steps=["main", "upsell_2", "thank_you"], look_plan={"class-upsell-2": "failed"})
        result = case.handle()
        self.assertEqual(("failed", "check_failed"), (result["state"], result["failure_code"]))
        details = result["details"]
        self.assertFalse(details["finished"])
        self.assertIn("upsell_2", result["message"])
        self.assertIn("polish is 7", result["message"])
        by_step = {item["step"]: item for item in details["steps"]}
        self.assertEqual("passed", by_step["main"]["look_receipt"]["status"])
        self.assertEqual("passed", by_step["thank_you"]["look_receipt"]["status"])
        failed = by_step["upsell_2"]["look_receipt"]
        self.assertEqual("failed", failed["status"])
        self.assertTrue(any("polish is 7" in line for line in failed["failing_lines"]), failed["failing_lines"])
        self.assertEqual(7.9, failed["average"])
        body = case.paper_revision("class-upsell-2")["body"]
        self.assertTrue(body["needs_look"])
        self.assertEqual("failed", body["look_receipt"]["status"])
        set_body = case.page_sets()[-1]["body"]
        self.assertFalse(set_body["finished"])
        self.assertEqual(["passed", "failed", "passed"], [s["look_status"] for s in set_body["steps"]])

    def test_no_sight_means_the_step_fails_and_the_set_is_not_finished(self):
        case = rig.Rig(self, steps=["main", "thank_you"], look_plan={"class-thanks": "no_sight"})
        result = case.handle()
        self.assertEqual(("failed", "check_failed"), (result["state"], result["failure_code"]))
        self.assertFalse(result["details"]["finished"])
        by_step = {item["step"]: item for item in result["details"]["steps"]}
        self.assertEqual("no_sight", by_step["thank_you"]["look_receipt"]["status"])
        self.assertIn("thank_you", result["message"])

    def test_a_refused_look_names_the_step_and_the_set_is_not_finished(self):
        case = rig.Rig(self, steps=["main", "thank_you"], look_plan={"class-main": "refused"})
        result = case.handle()
        self.assertEqual(("failed", "check_failed"), (result["state"], result["failure_code"]))
        self.assertFalse(result["details"]["finished"])
        self.assertIn("main", result["message"])

    def test_a_claimed_pass_the_result_file_itself_contradicts_is_refused_and_named(self):
        claims = {
            "a failing line": {"failing_lines": [{"look": 1, "line": "polish", "score": 7, "reason": "section 2 is cramped"}]},
            "an automatic fail": {"automatic_fails": [{"look": 2, "fail": "text runs off the page"}]},
            "a counted look below the pass mark": {"averages": {"1": 8.0, "2": 9.0}, "counted": [1, 2]},
            "a counted look with no average": {"averages": {"2": 8.8}, "counted": [1, 2]},
            "a counted look average that is no number": {"averages": {"1": True, "2": 9.0}, "counted": [1, 2]},
        }
        for name, claim in claims.items():
            with self.subTest(claim=name):
                case = rig.Rig(self, steps=["main", "thank_you"], look_plan={"class-main": claim})
                result = case.handle()
                self.assertEqual(("failed", "check_failed"), (result["state"], result["failure_code"]))
                self.assertFalse(result["details"]["finished"])
                self.assertIn("did not pass for main (refused", result["message"])
                by_step = {item["step"]: item["look_receipt"] for item in result["details"]["steps"]}
                self.assertEqual(("refused", "passed"), (by_step["main"]["status"], by_step["thank_you"]["status"]))
                self.assertTrue(case.paper_revision("class-main")["body"]["needs_look"])
                self.assertFalse(case.page_sets()[-1]["body"]["finished"])
                if "failing_lines" in claim:
                    self.assertTrue(any("polish is 7" in line for line in by_step["main"]["failing_lines"]))
                if "automatic_fails" in claim:
                    self.assertEqual(["look 2: text runs off the page"], by_step["main"]["automatic_fails"])

    def test_a_pass_in_which_both_looks_count_is_a_pass(self):
        case = rig.Rig(self, steps=["main", "thank_you"], look_plan={"class-main": {"counted": [1, 2]}})
        result = case.handle()
        self.assertEqual("done", result["state"], result["message"])
        receipt = result["details"]["steps"][0]["look_receipt"]
        self.assertEqual(("passed", 2, 8.6), (receipt["status"], receipt["round"], receipt["average"]))

    def test_a_third_look_is_asked_for_when_the_two_looks_disagree_and_the_middle_one_counts(self):
        case = rig.Rig(self, steps=["main", "thank_you"], look_plan={"class-main": "third_look_then_passed"})
        result = case.handle()
        self.assertEqual("done", result["state"], result["message"])
        self.assertEqual(2, case.host.verify_count["class-main"])
        self.assertEqual(["class-main", "class-main"], [k for k, _ in case.host.reviewer_calls if k == "class-main"])
        passed = {item["step"]: item for item in result["details"]["steps"]}["main"]["look_receipt"]
        self.assertEqual("passed", passed["status"])
        self.assertEqual(8.8, passed["average"])  # the counted look (the middle one of three) after the third pass

    def test_three_failed_looks_are_blocked_and_the_step_is_named(self):
        case = rig.Rig(self, steps=["main", "thank_you"], look_plan={"class-main": "third_look_then_failed"})
        result = case.handle()
        self.assertEqual(("failed", "check_failed"), (result["state"], result["failure_code"]))
        self.assertFalse(result["details"]["finished"])
        self.assertIn("main", result["message"])
        receipt = {item["step"]: item for item in result["details"]["steps"]}["main"]["look_receipt"]
        self.assertEqual("blocked", receipt["status"])
        self.assertTrue(receipt["failing_lines"])

    def test_design_system_2_is_asked_of_a_wrapper_that_accepts_it_and_not_of_one_that_does_not(self):
        case = rig.Rig(self, steps=["main", "upsell", "thank_you"],
                       host_kw={"help_design_system": ("upsell_wrapper.py",)})
        result = case.handle()
        self.assertEqual("done", result["state"], result["message"])
        builds = [call["argv"] for call in case.host.children
                  if any(str(a).endswith(("upsell_wrapper.py", "landing_bridge.py", "translate_thank_you_result.py"))
                         for a in call["argv"]) and "--help" not in call["argv"]]
        by_script = {Path(argv[1]).name: argv for argv in builds}
        self.assertIn("--design-system", by_script["upsell_wrapper.py"])
        self.assertEqual("2", by_script["upsell_wrapper.py"][by_script["upsell_wrapper.py"].index("--design-system") + 1])
        self.assertNotIn("--design-system", by_script["landing_bridge.py"])
        self.assertNotIn("--design-system", by_script["translate_thank_you_result.py"])
        paper = {pk: case.paper_revision(pk)["body"]["design_system"] for pk in ("class-main", "class-upsell", "class-thanks")}
        self.assertEqual({"class-main": 1, "class-upsell": 2, "class-thanks": 1}, paper)

    def test_when_the_wrapper_does_not_offer_the_flag_nothing_is_forced_on_it(self):
        case = rig.Rig(self, steps=["main", "upsell", "thank_you"])
        result = case.handle()
        self.assertEqual("done", result["state"], result["message"])
        for call in case.host.children:
            self.assertNotIn("--design-system", call["argv"])
        self.assertEqual(1, case.paper_revision("class-upsell")["body"]["design_system"])

    def test_a_page_that_cannot_be_pictured_fails_its_step(self):
        case = rig.Rig(self, steps=["main", "thank_you"], look_plan={"class-main": "render_fails"})
        result = case.handle()
        self.assertEqual(("failed", "check_failed"), (result["state"], result["failure_code"]))
        self.assertFalse(result["details"]["finished"])
        self.assertIn("main", result["message"])
        receipt = {item["step"]: item for item in result["details"]["steps"]}["main"]["look_receipt"]
        self.assertEqual("refused", receipt["status"])
        self.assertTrue(any("render_page.py" in line for line in receipt["failing_lines"]), receipt["failing_lines"])

    def test_the_look_is_given_the_open_popup_form_of_a_page_that_has_one_and_only_of_that_page(self):
        html = rig.page_html("landing").replace("</main>", '</main><div class="sl-popup-overlay" hidden></div>')
        case = rig.Rig(self, steps=["main", "thank_you"], host_kw={"html_overrides": {"landing": html}})
        result = case.handle()
        self.assertEqual("done", result["state"], result["message"])
        given = {page_key: [argv[i + 1] for i, a in enumerate(argv) if a == "--picture"] for page_key, argv in case.host.look_calls}
        page = ["full-390=render/full-390/390.png", "full-1440=render/full-1440/1440.png"]
        form = ["form-390=render/form-390/390.png", "form-1440=render/form-1440/1440.png"]
        self.assertEqual({"class-main": page + form, "class-thanks": page}, given)

    def test_no_reviewer_session_means_no_pass(self):
        case = rig.Rig(self, steps=["main", "thank_you"], host_kw={"reviewer_unavailable": True})
        result = case.handle()
        self.assertEqual(("failed", "check_failed"), (result["state"], result["failure_code"]))
        self.assertFalse(result["details"]["finished"])
        receipt = result["details"]["steps"][0]["look_receipt"]
        self.assertEqual("refused", receipt["status"])
        self.assertTrue(any("reviewer session" in line for line in receipt["failing_lines"]), receipt["failing_lines"])


class BuildFailureAndGateTest(unittest.TestCase):
    def test_the_full_funnel_gate_must_allow_p4_or_nothing_starts(self):
        case = rig.Rig(self, steps=["main", "thank_you"],
                       gate_answer=lambda client_id, run_id, step: None)
        result = case.handle()
        self.assertEqual(("refused", "missing_prerequisite"), (result["state"], result["failure_code"]))
        self.assertIn("does not know this run", result["message"])
        self.assertEqual(case.host.children, [])

        case = rig.Rig(self, steps=["main", "thank_you"],
                       gate_answer=lambda client_id, run_id, step: {"allowed": False, "missing": ["P4 is not verified yet."]})
        result = case.handle()
        self.assertEqual(("refused", "missing_prerequisite"), (result["state"], result["failure_code"]))
        self.assertIn("P4 is not verified yet.", result["message"])
        self.assertEqual(case.host.children, [])

    def test_a_missing_skill_or_look_scripts_is_a_missing_prerequisite(self):
        case = rig.Rig(self, steps=["main", "thank_you"], skip_skills=(49,))
        result = case.handle()
        self.assertEqual(("failed", "missing_prerequisite"), (result["state"], result["failure_code"]))
        self.assertIn("Skill 49", result["message"])

        empty = rig.Rig(self, steps=["main", "thank_you"], skip_skills=(71,))
        result = empty.handle()
        self.assertEqual(("failed", "missing_prerequisite"), (result["state"], result["failure_code"]))
        self.assertIn("Skill 71", result["message"])

    def test_missing_adapter_config_key_or_request_is_named(self):
        case = rig.Rig(self, steps=["main", "thank_you"])
        (case.work_dir / "adapters.json").unlink()
        result = case.handle()
        self.assertEqual(("failed", "missing_prerequisite"), (result["state"], result["failure_code"]))
        self.assertIn("adapters.json", result["message"])

        adapters = rig.default_adapters()
        del adapters["adapters"]["thank_you"]
        case = rig.Rig(self, steps=["main", "thank_you"], adapters=adapters)
        result = case.handle()
        self.assertEqual(("failed", "missing_prerequisite"), (result["state"], result["failure_code"]))
        self.assertIn("thank_you", result["message"])
        self.assertIn("adapters.thank_you", result["message"])
        self.assertEqual([b for b in case.host.built], ["landing"], "the main step was built before the missing lane stopped the set")

        case = rig.Rig(self, steps=["main", "thank_you"], write_requests=False)
        result = case.handle()
        self.assertEqual(("failed", "missing_prerequisite"), (result["state"], result["failure_code"]))
        self.assertIn("request-landing.json", result["message"])

    def test_a_missing_work_folder_is_a_missing_prerequisite(self):
        case = rig.Rig(self, steps=["main", "thank_you"], seed_work=False)
        result = case.handle()
        self.assertEqual(("failed", "missing_prerequisite"), (result["state"], result["failure_code"]))
        self.assertIn("page-set/class/work", result["message"])

    def test_a_refused_wrapper_is_a_failed_step_and_a_silent_one_is_unknown(self):
        case = rig.Rig(self, steps=["main", "thank_you"], world="refuses")
        result = case.handle()
        self.assertEqual(("failed", "provider_refused"), (result["state"], result["failure_code"]))
        self.assertIn("main", result["message"])
        self.assertFalse(case.page_sets()[-1]["body"]["finished"])

        case = rig.Rig(self, steps=["main", "thank_you"], world="no_answer")
        result = case.handle()
        self.assertEqual(("unknown", "after_reconcile"), (result["state"], result["retry"]))
        self.assertIn("main", result["message"])

    def test_a_builder_that_leaves_no_result_or_no_html_stops_its_step(self):
        case = rig.Rig(self, steps=["main", "thank_you"], host_kw={"result_world": {"landing": "no_result"}})
        result = case.handle()
        self.assertEqual(("failed", "check_failed"), (result["state"], result["failure_code"]))
        self.assertIn("main", result["message"])

        case = rig.Rig(self, steps=["main", "thank_you"], host_kw={"result_world": {"landing": "no_html"}})
        result = case.handle()
        self.assertEqual(("failed", "check_failed"), (result["state"], result["failure_code"]))
        self.assertIn("main", result["message"])
        self.assertIn("no HTML file", result["message"])

    def test_skill49s_p5_fragment_is_the_fallback_page_when_no_html_artifact_is_listed(self):
        case = rig.Rig(self, steps=["main", "thank_you"], host_kw={"result_world": {"landing": "no_html"}})
        (case.work_dir / "pages").mkdir(parents=True, exist_ok=True)
        (case.work_dir / "pages" / "main.fragment.html").write_text(rig.page_html("fragment-main"), encoding="utf-8")
        result = case.handle()
        self.assertEqual("done", result["state"], result["message"])
        kept = (Path(case.host.folder) / case.paper_revision("class-main")["body"]["html_file"]).read_text(encoding="utf-8")
        self.assertIn("fragment-main", kept)

    def test_a_long_set_key_that_makes_an_invalid_page_key_is_refused(self):
        case = rig.Rig(self, set_key="a" * 125, steps=["main", "thank_you"])
        result = case.handle()
        self.assertEqual(("refused", "invalid_input"), (result["state"], result["failure_code"]))
        self.assertIn("page key", result["message"])
        self.assertEqual(case.host.children, [])


if __name__ == "__main__":
    unittest.main()
