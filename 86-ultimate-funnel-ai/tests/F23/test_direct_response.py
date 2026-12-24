"""F23: the dedicated direct-response stack (Skill 56), chosen by style direct_response."""
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import rig  # noqa: E402

DR_STEPS = ["main", "upsell", "downsell", "thank_you"]


class DirectResponseTest(unittest.TestCase):
    def test_a_direct_response_set_runs_skill56s_front_door_once_and_looks_at_each_step_fragment(self):
        case = rig.Rig(self, style="direct_response", steps=DR_STEPS)
        result = case.handle()
        self.assertEqual("done", result["state"], result["message"])
        details = result["details"]
        self.assertTrue(details["finished"])
        self.assertEqual(["class-main", "class-upsell", "class-downsell", "class-thanks"],
                         [item["page_key"] for item in details["steps"]])
        self.assertEqual(1, len(case.host.entry_calls))
        argv = case.host.entry_calls[0]
        self.assertEqual("sales-page-assets-entry.sh", Path(argv[1]).name)
        self.assertEqual(["--run-dir", str(case.work_dir)], argv[2:])
        self.assertEqual(4, len(case.host.look_calls))
        for page_key, look_argv in case.host.look_calls:
            self.assertIn("--look-only", look_argv)
        # main and upsell take variant a from the manifest, not b
        main_html = (Path(case.host.folder) / case.paper_revision("class-main")["body"]["html_file"]).read_text(encoding="utf-8")
        upsell_html = (Path(case.host.folder) / case.paper_revision("class-upsell")["body"]["html_file"]).read_text(encoding="utf-8")
        self.assertIn("A main", main_html)
        self.assertIn("A upsell", upsell_html)
        self.assertEqual({"main": "sales", "upsell": "upsell", "downsell": "downsell", "thank_you": "thank_you"},
                         {s["step"]: case.paper_revision(s["page_key"])["body"]["page_kind"]
                          for s in details["steps"]})
        for item in details["steps"]:
            self.assertEqual(1, case.paper_revision(item["page_key"])["body"]["design_system"],
                             "the direct-response stack is not a Skill 71 wrapper: nothing is asked of it")

    def test_skill56_is_told_which_model_of_the_client_wrote_the_words(self):
        named = {"SP_CONTENT_MODEL": "client-model", "SP_CONTENT_PROVIDER": "client-provider"}
        case = rig.Rig(self, style="direct_response", steps=DR_STEPS, host_kw={"settings": named})
        self.assertEqual("done", case.handle()["state"])
        [given] = [child["settings"] for child in case.host.children if str(child["argv"][1]).endswith("sales-page-assets-entry.sh")]
        self.assertEqual(sorted(named), given, "without them its front door refuses every direct-response set")

    def test_steps_the_direct_response_stack_does_not_build_are_refused(self):
        for bad in ("checkout", "upsell_2", "downsell_2"):
            with self.subTest(step=bad):
                steps = ["main", bad, "thank_you"]
                case = rig.Rig(self, style="direct_response", steps=steps)
                result = case.handle()
                self.assertEqual(("refused", "invalid_input"), (result["state"], result["failure_code"]))
                self.assertIn(bad, result["message"])
                self.assertIn("direct-response", result["message"])
                self.assertEqual(case.host.children, [])

    def test_a_missing_page_in_the_manifest_stops_the_set_before_the_certified_run(self):
        case = rig.Rig(self, style="direct_response", steps=DR_STEPS)
        manifest = json.loads((case.work_dir / "funnel-manifest.json").read_text(encoding="utf-8"))
        manifest["steps"] = [s for s in manifest["steps"] if s["stage"] != "thank-you"]
        (case.work_dir / "funnel-manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        result = case.handle()
        self.assertEqual(("failed", "missing_prerequisite"), (result["state"], result["failure_code"]))
        self.assertIn("thank_you", result["message"])
        self.assertEqual(case.host.entry_calls, [], "no certified run starts when a requested page is absent")

    def test_a_missing_fragment_file_is_named(self):
        case = rig.Rig(self, style="direct_response", steps=DR_STEPS)
        (case.work_dir / "pages" / "downsell-1.fragment.html").unlink()
        result = case.handle()
        self.assertEqual(("failed", "missing_prerequisite"), (result["state"], result["failure_code"]))
        self.assertIn("downsell", result["message"])
        self.assertIn("pages/downsell-1.fragment.html", result["message"])
        self.assertEqual(case.host.entry_calls, [])

    def test_a_missing_manifest_is_a_missing_prerequisite(self):
        case = rig.Rig(self, style="direct_response", steps=DR_STEPS, write_manifest=False)
        result = case.handle()
        self.assertEqual(("failed", "missing_prerequisite"), (result["state"], result["failure_code"]))
        self.assertIn("funnel manifest", result["message"])

    def test_a_refused_front_door_fails_the_set(self):
        case = rig.Rig(self, style="direct_response", steps=DR_STEPS, host_kw={"dr_refuses": True})
        result = case.handle()
        self.assertEqual(("failed", "provider_refused"), (result["state"], result["failure_code"]))
        self.assertIn("Skill 56's front door refused", result["message"])
        self.assertEqual(case.page_revisions(), [])

    def test_optional_steps_cannot_make_a_dead_end_in_a_direct_response_set(self):
        case = rig.Rig(self, style="direct_response", steps=["main", "downsell", "thank_you"])
        result = case.handle()
        self.assertEqual(("refused", "invalid_input"), (result["state"], result["failure_code"]))
        self.assertIn("dead end", result["message"])
        self.assertEqual(case.host.children, [])

    def test_a_direct_response_set_runs_without_a_signature_launch_record(self):
        case = rig.Rig(self, style="direct_response", steps=DR_STEPS)
        (case.work_dir / "launch.json").unlink()
        result = case.handle()
        self.assertEqual("done", result["state"], result["message"])
        self.assertTrue(result["details"]["finished"])

    def test_a_launch_record_that_is_staged_is_still_reviewed_for_a_direct_response_set(self):
        launch = rig.launch_record()
        for offer in launch["offers"]:
            offer["prices"][0]["approval_status"] = "recommended_unapproved"
        case = rig.Rig(self, style="direct_response", steps=DR_STEPS, launch=launch)
        result = case.handle()
        self.assertEqual(("failed", "check_failed"), (result["state"], result["failure_code"]))
        self.assertIn("has no approved price", result["message"])
        self.assertEqual(case.host.children, [])


if __name__ == "__main__":
    unittest.main()
