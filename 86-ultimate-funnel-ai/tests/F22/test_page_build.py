"""F22-A3, F22-A6, F22-A7, F22-A8: one page built through Skill 71 and reported as events."""
import hashlib
import importlib.util
import json
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import rig  # noqa: E402
from ufa.adapters.skill71 import skill71  # noqa: E402
from ufa.core.contracts import records, stand_ins  # noqa: E402
from ufa.core.contracts.interfaces import Refusal  # noqa: E402

REPO = Path(__file__).resolve().parents[3]
SKILL71 = REPO / "71-blackceo-signature-page"
SHARED_SUPPORT = REPO / "shared-utils" / "signature_launch" / "design" / "version_b" / "tests" / "support.py"


def build(r):
    return r.adapter.handle(rig.fresh_command("page.build"))


def stage_event(number, stage, kind="stage_closed"):
    return {"event_id": f"skill71-{number}", "event_type": kind, "schema_version": "1.0",
            "emitted_at": "2026-12-22T14:30:00Z", "run_id": "skill71-run-1", "stage": stage,
            "receipt_status": "pass", "closed_at": "2026-12-22T14:30:00Z"}


class FixedReporter(stand_ins.StageReporterStandIn):
    """A K03 stand-in that stamps its own stage and stage state; the adapter must not override them."""

    def add_stage(self, event, campaign, earlier_events):
        event = dict(event)
        event.update(stage="pages", stage_state="waiting_on_owner")
        return records.check("step_event", event)


class TestEveryPageIsAskedForDesignSystemTwo(unittest.TestCase):
    def test_the_request_carries_design_system_2_temperature_and_the_ad_match_brief(self):
        r = rig.Rig(self)
        base = rig.fresh_command("page.build")
        inputs = {**base["inputs"], "visitor_temperature": "warm"}
        result = r.adapter.handle({**base, "inputs": inputs})
        self.assertEqual("done", result["state"], result["message"])
        intake = r.called("write_intake.py")
        self.assertEqual(1, len(intake))
        argv = intake[0]
        self.assertEqual("2", argv[argv.index("--design-system") + 1])
        self.assertEqual("warm", argv[argv.index("--traffic-temperature") + 1])
        self.assertEqual("0", argv[argv.index("--image-cap") + 1])
        self.assertNotIn("--allow-paid", argv)
        brief_file = Path(argv[argv.index("--ad-match") + 1])
        self.assertTrue(brief_file.is_file())
        self.assertEqual(inputs["ad_match_brief"], json.loads(brief_file.read_text(encoding="utf-8")))
        self.assertTrue(str(brief_file).startswith(str(Path(r.workspace) / "runs" / "client-a" / "run-a")))

    def test_design_system_1_is_refused_and_the_old_way_is_never_built(self):
        r = rig.Rig(self)
        base = rig.fresh_command("page.build")
        result = r.adapter.handle({**base, "inputs": {**base["inputs"], "design_system": 1}})
        self.assertEqual(("refused", "invalid_input"), (result["state"], result["failure_code"]))
        self.assertIn("design system 2", result["message"])
        self.assertEqual([], r.host.children)

    def test_the_design_record_and_look_receipt_are_stored_with_the_revision(self):
        r = rig.Rig(self)
        result = build(r)
        self.assertEqual("done", result["state"], result["message"])
        latest = r.store.get("client-a", "page_revision", "run-a:solo:A")
        self.assertEqual(2, latest["revision"])
        body = latest["body"]
        self.assertEqual("cover-story", body["design_record"]["layout"])
        self.assertEqual("bold-stage", body["design_record"]["direction"])
        self.assertEqual(["hero", "close"], body["design_record"]["sections"])
        self.assertEqual("passed", body["look_receipt"]["status"])
        for kept in (body["design_record"]["file"], body["look_receipt"]["file"], body["html_file"]):
            self.assertTrue(kept.startswith("runs/client-a/run-a/"), kept)
            self.assertTrue((Path(r.workspace) / kept).is_file(), kept)
        self.assertEqual(hashlib.sha256((Path(r.workspace) / body["design_record"]["file"]).read_bytes()).hexdigest(),
                         body["design_record"]["sha256"])
        self.assertEqual(hashlib.sha256((Path(r.workspace) / body["look_receipt"]["file"]).read_bytes()).hexdigest(),
                         body["look_receipt"]["sha256"])
        self.assertEqual(result["details"]["design_record"], body["design_record"])
        self.assertEqual(result["details"]["look_receipt"], body["look_receipt"])
        self.assertFalse(body["needs_look"])

    def test_a_page_without_a_passing_look_receipt_is_never_offered_or_finished(self):
        r = rig.Rig(self, look_plan=[rig.look_doc("failed", failing_lines=[("type", "headline is small")]),
                                     rig.look_doc("failed", failing_lines=[("type", "still small")]),
                                     rig.look_doc("failed", failing_lines=[("type", "still too small")])])
        result = build(r)
        self.assertEqual(("failed", "check_failed"), (result["state"], result["failure_code"]))
        latest = r.store.get("client-a", "page_revision", "run-a:solo:A")
        self.assertEqual("blocked", latest["body"]["look_receipt"]["status"])
        self.assertTrue(latest["body"]["needs_look"])
        states = [c["state"] for c in r.card_events()]
        self.assertEqual(["blocked"], states, "only the blocked-look card; no finished page card")
        self.assertEqual(3, sum(1 for e in r.step_events() if e["step"] == "page.look"))

    def test_a_passing_report_without_its_proof_is_never_accepted(self):
        r = rig.Rig(self, look_plan=[{"schema": "skill71-look-result/v1", "status": "passed",
                                      "failing_lines": [], "automatic_fails": []}])
        result = build(r)
        self.assertEqual(("failed", "check_failed"), (result["state"], result["failure_code"]))
        self.assertIn("look receipt", result["message"])
        self.assertEqual([], r.card_events())
        self.assertIsNone(r.store.get("client-a", "page_revision", "run-a:solo:A", revision=2))

    def test_skill_71_without_design_system_2_is_a_missing_prerequisite(self):
        r = rig.Rig(self, help_output="usage: write_intake.py [--page-version] [--page-kind] [--image-cap]")
        result = build(r)
        self.assertEqual(("failed", "missing_prerequisite"), (result["state"], result["failure_code"]))
        self.assertIn("design system 2", result["message"])
        self.assertTrue(result["recovery_action"])
        self.assertEqual(1, len(r.host.children), "only the readiness probe ran")
        self.assertEqual([], r.step_events())
        self.assertEqual([], r.card_events())

    def test_a_machine_without_skill_71_is_a_missing_prerequisite(self):
        r = rig.Rig(self, skills=False)
        result = build(r)
        self.assertEqual(("failed", "missing_prerequisite"), (result["state"], result["failure_code"]))
        self.assertIn("Skill 71", result["message"])
        self.assertEqual([], r.host.children)
        self.assertEqual([], r.card_events())

    def test_a_paid_picture_limit_needs_its_owner_yes(self):
        r = rig.Rig(self)
        base = rig.fresh_command("page.build")
        result = r.adapter.handle({**base, "inputs": {**base["inputs"], "picture_limit": 2, "picture_approval_id": None}})
        self.assertEqual(("refused", "not_authorized", "after_owner"),
                         (result["state"], result["failure_code"], result["retry"]))
        self.assertEqual([], r.host.children)
        ok = r.adapter.handle({**base, "inputs": {**base["inputs"], "picture_limit": 2, "picture_approval_id": "approval-1"}})
        self.assertEqual("done", ok["state"], ok["message"])
        argv = r.called("write_intake.py")[0]
        self.assertEqual("2", argv[argv.index("--image-cap") + 1])


class TestLandingKinds(unittest.TestCase):
    def test_each_landing_kind_asks_skill_71_for_a_kind_it_knows(self):
        self.assertEqual(("sales", "standard"), skill71.skill71_kind("sales"))
        for kind in ("opt_in", "webinar", "booking", "challenge"):
            self.assertEqual(("opt_in", "long-form"), skill71.skill71_kind(kind))

    def test_a_webinar_page_is_requested_as_the_opt_in_kind(self):
        r = rig.Rig(self)
        base = rig.fresh_command("page.build")
        result = r.adapter.handle({**base, "inputs": {**base["inputs"], "page_kind": "webinar"}})
        self.assertEqual("done", result["state"], result["message"])
        argv = r.called("write_intake.py")[0]
        self.assertEqual("opt_in", argv[argv.index("--page-kind") + 1])
        self.assertEqual("long-form", argv[argv.index("--page-version") + 1])

    def test_a_refused_page_check_stops_the_build_before_any_revision_is_stored(self):
        r = rig.Rig(self, check_failures={"conversion_check.py": (1, "FAIL: the first phone screen holds no button")})
        result = build(r)
        self.assertEqual(("failed", "check_failed"), (result["state"], result["failure_code"]))
        self.assertIn("conversion_check.py", result["message"])
        self.assertIsNone(r.store.get("client-a", "page_revision", "run-a:solo:A", revision=2))
        self.assertEqual([], r.card_events())
        self.assertEqual(2, len([e for e in r.step_events() if e["step"] == "page.section"]),
                         "the sections Skill 71 reported are still passed on")


class TestTheFontStageComesBeforeTheAssembler(unittest.TestCase):
    MAP = "font-action-plan/font-map.json"

    def test_fu6_a_run_without_its_font_map_is_refused_before_the_assembler_is_called(self):
        blocked = stage_event(1, "font-action-plan", "stage_blocked")
        blocked["failures"] = ["the brand fonts are not documented"]
        r = rig.Rig(self, font_map=False, run_events=[blocked])
        result = build(r)
        records.check("result", result)
        self.assertEqual(("refused", "missing_prerequisite"), (result["state"], result["failure_code"]), result["message"])
        self.assertIn(self.MAP, result["message"])
        self.assertIn("font-action-plan stage", result["message"])
        self.assertEqual((1, 0), (len(r.called("write_intake.py")), len(r.called("assemble_page.py"))))
        self.assertFalse((Path(r.host.run_folder(rig.CLIENT, rig.RUN)) / self.MAP).exists(), "no font map is made up")
        self.assertIsNone(r.store.get("client-a", "page_revision", "run-a:solo:A", revision=2))
        self.assertEqual([], r.card_events())
        steps = r.step_events()
        self.assertEqual([("page.design", "failed")], [(e["step"], e["state"]) for e in steps])
        self.assertIn("the brand fonts are not documented", steps[0]["line"])

    def test_fu6_a_run_that_has_its_font_map_keeps_it_byte_for_byte(self):
        r = rig.Rig(self)
        result = build(r)
        self.assertEqual("done", result["state"], result["message"])
        self.assertEqual(1, len(r.called("assemble_page.py")))
        self.assertEqual(rig.FONT_MAP, (Path(r.host.run_folder(rig.CLIENT, rig.RUN)) / self.MAP).read_bytes())


class RealBuildHost(rig.ScriptedSkill71Host):
    """The rig's host, with the real write_intake.py and the real assemble_page.py; every other script stays scripted.

    The measured design check needs a browser, so only its first question is asked: does Skill 71's own resolver give
    this run its brand?"""

    def __init__(self, folder, **more):
        super().__init__(folder, skills={71: str(SKILL71)}, **more)

    def _child(self, argv, environment, folder, input_text, timeout_seconds):
        if Path(argv[1]).name == "validate_design.py":
            argv = [argv[0], str(SKILL71 / "scripts/brand_colors.py"), "check", argv[2]]
        elif Path(argv[1]).name not in ("write_intake.py", "assemble_page.py"):
            return super()._child(argv, environment, folder, input_text, timeout_seconds)
        return stand_ins._real_child(argv, {**environment, "TMPDIR": self.folder.as_posix(), "PYTHONDONTWRITEBYTECODE": "1"},
                                     folder, input_text, timeout_seconds)


class TestTheClientsDesignStyleAndBrandFile(unittest.TestCase):
    """F22FU7: write_intake.py writes intake.json whole, so page.build hands back what the client chose."""

    OWNER = "Fixture Own Your Week"  # the business the design fixture's brand is filed under

    @staticmethod
    def keep_intake(r, **intake):
        r.host.keep_file(rig.CLIENT, rig.RUN, "intake.json", json.dumps(intake).encode("utf-8"))

    def test_fu7_a_kept_design_style_and_brand_file_are_handed_to_the_intake(self):
        r = rig.Rig(self)
        self.keep_intake(r, design_style="B", design_style_source="recommended_accepted", brand_file="private/client.json")
        result = build(r)
        self.assertEqual("done", result["state"], result["message"])
        argv = r.called("write_intake.py")[0]
        self.assertNotIn("--answers-file", argv)
        self.assertEqual(["B", "recommended_accepted", "private/client.json"],
                         [argv[argv.index(flag) + 1] for flag in ("--design-style", "--design-style-source", "--brand-file")])
        self.keep_intake(r, design_style="C", brand_file="private/client.json")  # an intake that names no source
        self.assertEqual("done", build(r)["state"])
        argv = r.called("write_intake.py")[1]
        self.assertEqual("client_choice", argv[argv.index("--design-style-source") + 1])

    def test_fu7_a_kept_answers_file_is_handed_over_instead_of_the_three_flags(self):
        for where in ("under the run folder", "absolute", "named but not there"):
            with self.subTest(where):
                r = rig.Rig(self)
                run_dir = Path(r.host.run_folder(rig.CLIENT, rig.RUN))
                if where != "named but not there":
                    r.host.keep_file(rig.CLIENT, rig.RUN, "client/answers.json", b"{}")
                answers = run_dir / "client/answers.json"
                self.keep_intake(r, answers_file=str(answers) if where == "absolute" else "client/answers.json",
                                 design_style="A", brand_file="private/brand.json")
                result = build(r)
                self.assertEqual("done", result["state"], result["message"])
                argv = r.called("write_intake.py")[0]
                flags = [flag for flag in ("--answers-file", "--design-style", "--design-style-source", "--brand-file") if flag in argv]
                if where == "named but not there":
                    self.assertEqual(["--design-style", "--design-style-source", "--brand-file"], flags)
                else:
                    self.assertEqual(["--answers-file"], flags)
                    self.assertEqual(str(answers), argv[argv.index("--answers-file") + 1])

    def test_fu7_a_run_whose_intake_the_client_has_not_answered_is_refused_and_nothing_is_called(self):
        for name, kept in (("no intake.json", None), ("not an object", b"[]"),
                           ("what the old page.build left", b'{"design_style": null, "brand_file": "assets/brand/blackceo-brand.json"}'),
                           ("a style that is not one", b'{"design_style": "D", "brand_file": "private/brand.json"}'),
                           ("no brand file", b'{"design_style": "A", "brand_file": ""}')):
            with self.subTest(name):
                r = rig.Rig(self, intake=False)
                if kept is not None:
                    r.host.keep_file(rig.CLIENT, rig.RUN, "intake.json", kept)
                result = build(r)
                records.check("result", result)
                self.assertEqual(("refused", "missing_prerequisite"), (result["state"], result["failure_code"]), result["message"])
                self.assertEqual("This run has no page design style and brand file yet: Skill 71's intake has to be answered "
                                 "by the client first.", result["message"])
                self.assertEqual("Run Skill 71's write_intake.py for this run with the client's answers file (design style A, B or C "
                                 "and the client's brand), then ask again.", result["recovery_action"])
                self.assertEqual(([], []), (r.called("write_intake.py"), r.called("assemble_page.py")))
                self.assertEqual(kept, r.adapter._fetch(rig.CLIENT, rig.RUN, "intake.json"), "the kept intake is left as it was")

    def test_f60fu2_the_brand_owner_the_kept_intake_names_is_handed_over_and_the_client_id_when_it_names_none(self):
        for kept, handed in (("Example Company", "Example Company"), (None, "client-a"), ("", "client-a"), (" ", "client-a"),
                             (["Example Company"], "client-a")):
            for chosen in ({"design_style": "A", "brand_file": "private/brand.json"}, {"answers_file": "client/answers.json"}):
                with self.subTest(kept=kept, chosen=chosen):
                    r = rig.Rig(self)
                    r.host.keep_file(rig.CLIENT, rig.RUN, "client/answers.json", b"{}")
                    self.keep_intake(r, **chosen, **({} if kept is None else {"brand_owner": kept}))
                    result = build(r)
                    self.assertEqual("done", result["state"], result["message"])
                    argv = r.called("write_intake.py")[0]
                    self.assertEqual(handed, argv[argv.index("--brand-owner") + 1])

    def answered_run(self, **brand):
        """The run as the client's own intake leaves it, the business named as the brand's owner, and page.build asked of it."""
        spec = importlib.util.spec_from_file_location("f22_fu7_shared_support", str(SHARED_SUPPORT))
        support = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(support)
        r = rig.Rig(self, host_class=RealBuildHost)
        run_dir = Path(r.host.run_folder(rig.CLIENT, rig.RUN))
        # a sales page, standard form, design style A, brand file private/brand.json
        fixture = support.Fixture(run_dir, brand={**support.d13.BRAND, **brand})
        fixture.write("intake.json", {**fixture.intake, "brand_owner": self.OWNER})
        r.host.keep_file(rig.CLIENT, rig.RUN, fixture.brand["founder_photos"], rig.PNG_390)  # the intake wants the photo itself
        r.host.keep_file(rig.CLIENT, rig.RUN, "responsive-html/paste-ready.html", b"left here by an earlier Version B build")
        command = rig.fresh_command("page.build")
        command["inputs"].update(page_kind="sales", ad_match_brief=None)
        brand_file = run_dir / "private/brand.json"
        before = brand_file.read_bytes()
        result = r.adapter.handle(command)
        records.check("result", result)
        intake = json.loads((run_dir / "intake.json").read_text(encoding="utf-8"))
        self.assertIn("brand_flags", intake, "the real write_intake.py wrote this intake")
        self.assertEqual(self.OWNER, intake["brand_owner"], "the owner is the one the client's own intake named")
        self.assertEqual(before, brand_file.read_bytes())
        brand_colors = support.load("f22_brand_colors", SKILL71 / "scripts/brand_colors.py")
        return r, run_dir, fixture, result, brand_colors.resolve(run_dir)

    def test_f60fu2_another_owners_brand_is_still_refused(self):
        r, _run_dir, _fixture, result, resolution = self.answered_run(brand_id="another-company")
        self.assertEqual(("failed", "check_failed"), (result["state"], result["failure_code"]), result["message"])
        self.assertIn("palette belongs to brand_id 'another-company'", result["message"])
        self.assertIsNone(r.store.get(rig.CLIENT, "page_revision", "run-a:solo:A", revision=2), "no page is stored")
        self.assertFalse(resolution.ok)
        self.assertIn("another client's palette is never used", " ".join(resolution.tried))

    def test_fu7_the_real_intake_and_the_real_assembler_build_the_clients_page(self):
        r, run_dir, fixture, result, resolution = self.answered_run()
        brand_file = run_dir / "private/brand.json"
        self.assertEqual("done", result["state"], result["message"])
        self.assertEqual((True, brand_file), (resolution.ok, resolution.path), resolution.tried)
        intake = json.loads((run_dir / "intake.json").read_text(encoding="utf-8"))
        self.assertEqual(("A", "client_choice", "private/brand.json"),
                         (intake["design_style"], intake["design_style_source"], intake["brand_file"]))
        page, paste = ((Path(r.workspace) / result["details"]["html_file"]).read_text(encoding="utf-8"),
                       (run_dir / "responsive-html/page.txt").read_text(encoding="utf-8"))
        for colour in fixture.brand["palette"].values():
            self.assertIn(colour.lower(), page.lower(), "the page is drawn in the client's own colours")
        body = r.store.get(rig.CLIENT, "page_revision", "run-a:solo:A")["body"]
        self.assertEqual(paste, (Path(r.workspace) / body["paste_ready_file"]).read_text(encoding="utf-8"),
                         "the paste-ready text is the one the real assembler wrote in this build")
        self.assertIn(paste, page)
        argv = r.called("validate_page.py")[0]
        self.assertEqual(str(brand_file), argv[argv.index("--brand") + 1], "the page is checked against the client's brand file")

    def test_a_sales_page_planned_again_for_other_visitors_is_built_with_the_clients_checkout(self):
        r, run_dir, fixture, result, _resolution = self.answered_run()
        self.assertEqual("done", result["state"], result["message"])
        intake = json.loads((run_dir / "intake.json").read_text(encoding="utf-8"))
        self.assertEqual(fixture.intake["checkout_url"], intake.get("checkout_url"))
        for key in ("checkout_attestation", "approved_price"):
            self.assertEqual(fixture.intake["funnel_handoff"][key], intake["funnel_handoff"].get(key), key)
        self.assertEqual("missing_input", intake["funnel_handoff"]["status"], "what Skill 71 wrote anew stands")
        sys.path.insert(0, str(SKILL71 / "scripts"))
        self.addCleanup(sys.path.remove, str(SKILL71 / "scripts"))
        spec = importlib.util.spec_from_file_location(
            "f22_conversion_plan", REPO / "shared-utils/signature_launch/design/conversion/conversion_plan.py")
        planner = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(planner)
        plan = json.loads((run_dir / "conversion-plan.json").read_text(encoding="utf-8"))
        fixture.write("conversion-plan.json", {**plan, "action": planner.main_action(intake)})  # planned again, from the run's intake
        command = rig.fresh_command("page.build", command_id="command-warm", request_key="request-warm")
        command["inputs"].update(page_kind="sales", ad_match_brief=None, visitor_temperature="warm")
        again = r.adapter.handle(command)
        self.assertEqual("done", again["state"], again["message"])
        self.assertIn(fixture.intake["checkout_url"], (Path(r.workspace) / again["details"]["html_file"]).read_text(encoding="utf-8"))

    def test_a_page_planned_again_keeps_the_imported_launch_plan_and_the_publishing_target(self):
        r, run_dir, fixture, result, _resolution = self.answered_run()
        self.assertEqual("done", result["state"], result["message"])
        spec = importlib.util.spec_from_file_location("f22_launch_docs", SKILL71 / "tests/test_launch_profile.py")
        docs = importlib.util.module_from_spec(spec)
        with mock.patch.object(sys, "path", list(sys.path)):
            spec.loader.exec_module(docs)
        graph = docs.dump(docs.graph_doc())
        graph_hash = hashlib.sha256(graph).hexdigest()
        folder = Path(r.workspace) / "import"
        folder.mkdir()
        for name, raw in (("graph", graph), ("request", docs.dump(docs.request_doc(graph_hash))), ("launch", docs.dump(docs.launch_doc(graph_hash)))):
            (folder / f"{name}.json").write_bytes(raw)
        before = json.loads((run_dir / "intake.json").read_text(encoding="utf-8"))
        written = subprocess.run(
            [sys.executable, str(SKILL71 / "scripts/write_intake.py"), str(run_dir), "--page-version", "standard", "--page-kind", "sales",
             "--brand-owner", self.OWNER, "--brand-file", "private/brand.json", "--design-style", "A", "--image-cap", "0", "--design-system", "2",
             "--launch-context", str(folder / "request.json"), "--launch-record", str(folder / "launch.json"), "--route-graph", str(folder / "graph.json"),
             "--publish-target", "ghl", "--automation-scope", "workflows", "--ghl-pit-present", "--ghl-location-present",
             "--ghl-firebase-absent", "--firebase-choice", "backstop"], capture_output=True, text=True)
        self.assertEqual(0, written.returncode, written.stdout + written.stderr)
        imported = json.loads((run_dir / "intake.json").read_text(encoding="utf-8"))
        added = {key: value for key, value in imported.items() if key not in before}
        self.assertLessEqual({"launch", "launch_profile", "publish_target", "automation_scope", "credentials", "firebase_backstop_declared"}, set(added))
        fixture.write("intake.json", {**before, **added})  # the import, on the run whose plan already names its checkout
        command = rig.fresh_command("page.build", command_id="command-warm", request_key="request-warm")
        command["inputs"].update(page_kind="sales", ad_match_brief=None, visitor_temperature="warm")
        again = r.adapter.handle(command)
        self.assertEqual("done", again["state"], again["message"])
        intake = json.loads((run_dir / "intake.json").read_text(encoding="utf-8"))
        self.assertEqual(added, {key: intake.get(key) for key in added})
        self.assertEqual("warm", intake["traffic_temperature"], "what Skill 71 wrote anew stands")

    def test_fu7_a_run_whose_intake_names_no_brand_file_fails_the_check_and_never_reads_the_house_brand(self):
        for name, kept in (("no intake.json", None), ("no brand_file", b'{"design_style": "A"}')):
            for action in ("page.check", "page.add_question"):
                with self.subTest(name, action=action):
                    r = rig.Rig(self, intake=False)
                    if kept is not None:
                        r.host.keep_file(rig.CLIENT, rig.RUN, "intake.json", kept)
                    r.host.keep_file(rig.CLIENT, rig.RUN, "responsive-html/index.html", rig.FIXTURE_HTML.encode("utf-8"))
                    result = r.adapter.handle(rig.fresh_command(action))
                    records.check("result", result)
                    self.assertEqual(("failed", "missing_prerequisite"), (result["state"], result["failure_code"]), result["message"])
                    self.assertEqual(("intake.json names no brand_file for this client", "the brand file refused: intake.json names no brand_file for this client"),
                                     (result["message"], result["details"]["full_text"]))
                    self.assertEqual([], [argv for argv in r.argvs() if "--help" not in argv])
                    self.assertEqual(rig.FIXTURE_HTML.encode("utf-8"),
                                     r.host.fetch_file(rig.CLIENT, rig.RUN, "responsive-html/index.html"), "the page is left as it was")

    def test_fu7_the_clients_brand_file_is_read_in_the_run_folder_never_in_skill_71s(self):
        r = rig.Rig(self)
        for named in ("private/brand.json", "assets/brand/blackceo-brand.json", "/clients/a/brand.json"):
            with self.subTest(named):
                self.keep_intake(r, design_style="A", brand_file=named)
                self.assertEqual("done", r.adapter.handle(rig.fresh_command("page.check"))["state"])
                argv = r.called("validate_page.py")[-1]
                self.assertEqual(str(Path(r.host.run_folder(rig.CLIENT, rig.RUN)) / named), argv[argv.index("--brand") + 1])
        self.assertFalse([argv for argv in r.argvs() if str(r.skill_dir / "assets") in " ".join(map(str, argv))])


class TestStageAndSectionEvents(unittest.TestCase):
    def test_each_reported_stage_and_section_becomes_one_step_event(self):
        events = [stage_event(1, "intake"), stage_event(2, "copy"), stage_event(3, "responsive-html")]
        r = rig.Rig(self, run_events=events)
        result = build(r)
        self.assertEqual("done", result["state"], result["message"])
        steps = r.step_events()
        pairs = [(e["step"], e["state"]) for e in steps]
        self.assertEqual([("page.brief", "done"), ("page.words", "done"), ("page.assemble", "done")], pairs[:3])
        sections = [e for e in steps if e["step"] == "page.section"]
        self.assertEqual(2, len(sections), "one per section of Skill 71's design record")
        self.assertEqual(["Section hero is built.", "Section close is built."], [e["line"] for e in sections])
        looks = [e for e in steps if e["step"] == "page.look"]
        self.assertEqual(1, len(looks))
        for event in steps:
            records.check("step_event", event)

    def test_nothing_is_reported_when_skill_71_reported_no_stage(self):
        r = rig.Rig(self)  # the scripted Skill 71 writes no run events
        self.assertEqual("done", build(r)["state"])
        steps = r.step_events()
        self.assertEqual({"page.section", "page.look"}, {e["step"] for e in steps})

    def test_a_stage_blocked_report_is_a_failed_step(self):
        blocked = stage_event(1, "final-mockups", "stage_blocked")
        blocked["failures"] = ["design board is not approved"]
        r = rig.Rig(self, run_events=[blocked])
        self.assertEqual("done", build(r)["state"])
        step = next(e for e in r.step_events() if e["step"] == "page.design")
        self.assertEqual("failed", step["state"])
        self.assertIn("final-mockups", step["line"])
        self.assertIn("design board is not approved", step["line"])

    def test_a_blocked_stage_is_passed_on_even_when_the_build_stops(self):
        blocked = stage_event(1, "copy", "stage_blocked")
        blocked["failures"] = ["copy structure refused"]
        r = rig.Rig(self, run_events=[blocked], check_failures={"assemble_page.py": (1, "REFUSED: layout refused")})
        result = build(r)
        self.assertEqual(("failed", "provider_refused"), (result["state"], result["failure_code"]))
        steps = r.step_events()
        self.assertEqual(1, len(steps))
        self.assertEqual(("page.words", "failed"), (steps[0]["step"], steps[0]["state"]))
        self.assertIn("copy structure refused", steps[0]["line"])
        self.assertEqual([], r.card_events())

    def test_the_conversion_plan_takes_the_promise_of_the_brief_the_page_is_built_with(self):
        plan = {"ad_promise": None, "sections": ["1"]}
        r = rig.Rig(self)
        r.host.keep_file(rig.CLIENT, rig.RUN, "conversion-plan.json", json.dumps(plan).encode("utf-8"))
        brief = {**rig.fresh_command("page.build")["inputs"]["ad_match_brief"], "promise": "Outline your book  in one evening. It\u2019s free."}
        for given, wanted in ((brief, "Outline your book in one evening. It's free."), (None, None)):
            command = rig.fresh_command("page.build")
            command["inputs"]["ad_match_brief"] = given
            r.adapter.handle(command)
            kept = json.loads(r.host.fetch_file(rig.CLIENT, rig.RUN, "conversion-plan.json"))
            self.assertEqual({**plan, "ad_promise": wanted}, kept, "spelled as Skill 71's conversion_check.py reads the brief")

    def test_the_finished_page_is_one_card_event_naming_the_page_revision_pictures_and_html(self):
        r = rig.Rig(self, run_events=[stage_event(1, "responsive-html")])
        result = build(r)
        self.assertEqual("done", result["state"], result["message"])
        cards = r.card_events()
        self.assertEqual(1, len(cards))
        card = cards[0]
        records.check("card_event", card)
        self.assertEqual("page", card["card_kind"])
        self.assertEqual(2, card["record"]["revision"])
        self.assertEqual("run-a:solo:A", card["record"]["id"])
        latest = r.store.get("client-a", "page_revision", "run-a:solo:A")
        self.assertEqual(latest["body"]["html_file"], card["html_file"])
        self.assertEqual(latest["body"]["pictures"], card["pictures"])
        self.assertEqual({"phone", "desktop"}, {p["view"] for p in card["pictures"]})
        for rel in [card["html_file"]] + [p["file"] for p in card["pictures"]]:
            self.assertTrue(rel.startswith("runs/client-a/run-a/"), rel)
            self.assertFalse(Path(rel).is_absolute())
            self.assertTrue((Path(r.workspace) / rel).is_file(), rel)

    def test_a_card_event_for_a_record_that_does_not_exist_is_refused(self):
        r = rig.Rig(self)
        with self.assertRaises(Refusal):
            r.adapter.emit_page_card("client-a", "run-a", "run-a:missing:A", 1)
        self.assertEqual([], r.store.events("client-a", "run-a"))

    def test_a_card_event_for_a_missing_revision_of_a_real_page_is_refused(self):
        r = rig.Rig(self)
        with self.assertRaises(Refusal):
            r.adapter.emit_page_card("client-a", "run-a", "run-a:solo:A", 9)
        self.assertEqual([], r.store.events("client-a", "run-a"))


class TestStageAndStateComeFromK03(unittest.TestCase):
    def test_the_adapter_adds_no_stage_and_no_stage_state_itself(self):
        r = rig.Rig(self, reporter=rig.RecordingReporter(), run_events=[stage_event(1, "copy")])
        self.assertEqual("done", build(r)["state"])
        self.assertTrue(r.reporter.seen)
        for raw in r.reporter.seen:
            self.assertNotIn("stage", raw)
            self.assertNotIn("stage_state", raw)
        for event in r.step_events():
            self.assertEqual("pages", event["stage"])

    def test_the_stage_state_comes_from_the_stage_reporter(self):
        r = rig.Rig(self, reporter=FixedReporter())
        self.assertEqual("done", build(r)["state"])
        self.assertTrue(r.step_events())
        for event in r.step_events():
            self.assertEqual("waiting_on_owner", event["stage_state"])

    def test_building_is_in_progress_the_look_is_in_review_and_a_blocked_look_is_blocked(self):
        r = rig.Rig(self, reporter=rig.RecordingReporter(),
                    look_plan=[rig.look_doc("failed", failing_lines=[("type", "x")]), rig.look_doc("passed")])
        self.assertEqual("done", build(r)["state"])
        steps = r.step_events()
        for event in steps:
            self.assertEqual("pages", event["stage"])
            if event["step"] != "page.look":
                self.assertEqual("working", event["stage_state"], event["step"])
        looks = [e for e in steps if e["step"] == "page.look"]
        self.assertEqual(["checking", "checking"], [e["stage_state"] for e in looks])

        blocked = rig.Rig(self, reporter=rig.RecordingReporter(),
                          look_plan=[rig.look_doc("failed", failing_lines=[("type", "x")])] * 3)
        self.assertEqual("failed", build(blocked)["state"])
        states = [e["stage_state"] for e in blocked.step_events() if e["step"] == "page.look"]
        self.assertEqual(["checking", "checking", "failed"], states)


class TestLookReportsBecomeEvents(unittest.TestCase):
    FAILING = [("type", "headline is too small on a phone"), ("contrast", "body text is below 4.5 to 1")]

    def test_each_round_is_one_step_event_and_a_blocked_look_is_one_card_naming_the_lines(self):
        plan = [rig.look_doc("failed", failing_lines=self.FAILING[:1]),
                rig.look_doc("failed", failing_lines=self.FAILING),
                rig.look_doc("failed", failing_lines=self.FAILING)]
        r = rig.Rig(self, look_plan=plan)
        result = build(r)
        self.assertEqual("failed", result["state"])
        looks = [e for e in r.step_events() if e["step"] == "page.look"]
        self.assertEqual(["now", "now", "failed"], [e["state"] for e in looks])
        self.assertIn("round 1 of 3", looks[0]["line"])
        self.assertIn("round 2 of 3", looks[1]["line"])
        self.assertIn("blocked at round 3 of 3", looks[2]["line"])
        expected = ["type is 7: headline is too small on a phone",
                    "contrast is 7: body text is below 4.5 to 1"]
        for line in expected:
            self.assertIn(line, looks[2]["line"])
        cards = r.card_events()
        self.assertEqual(1, len(cards))
        card = cards[0]
        records.check("card_event", card)
        self.assertEqual("blocked", card["state"])
        self.assertEqual("page", card["card_kind"])
        self.assertEqual(expected, card["content"]["lines"])
        self.assertEqual(2, card["record"]["revision"])
        self.assertEqual(expected, result["details"]["failing_lines"])

    def test_an_explicit_blocked_report_is_blocked(self):
        r = rig.Rig(self, look_plan=[{"schema": "skill71-look-result/v1", "status": "blocked",
                                      "failing_lines": [{"line": "type", "score": 6, "reason": "too small"}],
                                      "automatic_fails": []}])
        self.assertEqual("failed", build(r)["state"])
        self.assertEqual(["type is 6: too small"], r.card_events()[0]["content"]["lines"])

    def test_a_passed_look_is_a_done_step_and_the_page_card_follows(self):
        r = rig.Rig(self, look_plan=[rig.look_doc("failed", failing_lines=[("type", "x")]),
                                     rig.look_doc("passed", average=8.9)])
        self.assertEqual("done", build(r)["state"])
        looks = [e for e in r.step_events() if e["step"] == "page.look"]
        self.assertEqual(["now", "done"], [e["state"] for e in looks])
        self.assertIn("round 2 of 3 passed (average 8.9)", looks[1]["line"])
        latest = r.store.get("client-a", "page_revision", "run-a:solo:A")
        self.assertEqual(latest["body"]["look_receipt"]["file"], looks[1]["result_ref"])
        cards = r.card_events()
        self.assertEqual(1, len(cards))
        self.assertEqual("draft", cards[0]["state"])
        self.assertEqual("page", cards[0]["card_kind"])

    def test_nothing_is_invented_when_skill_71_named_no_failing_line(self):
        r = rig.Rig(self, look_plan=[rig.look_doc("failed")])
        self.assertEqual("failed", build(r)["state"])
        look = next(e for e in r.step_events() if e["step"] == "page.look")
        self.assertNotIn("Still failing", look["line"])
        self.assertEqual([], r.card_events())

    def test_a_long_reviewer_note_on_the_page_card_ends_at_a_whole_sentence(self):
        first = "The headline in section 1 is clear and the pictures beside it show the work people do."
        note = first + (" Then it keeps going about one detail that is true and very long and never reaches a full stop before the three "
                        "hundred character mark because it runs on and on with more words one after another so the whole note is well over "
                        "three hundred characters long in total here")
        self.assertGreater(len(note), 300)
        r = rig.Rig(self, look_plan=[rig.look_doc("failed", failing_lines=[("type", note)])] * 3)
        result = build(r)
        self.assertEqual("failed", result["state"])
        self.assertEqual(["type is 7: " + first], result["details"]["failing_lines"])
        self.assertEqual(["type is 7: " + first], r.card_events()[0]["content"]["lines"], "the page card shows the whole sentence")
        plain = "word " * 80  # no whole sentence at all: only then does it end with "..."
        cut = skill71.look_failing_lines({"failing_lines": [{"line": "type", "score": 7, "reason": plain}]})
        self.assertEqual(1, len(cut))
        self.assertLessEqual(len(cut[0]), 300)
        self.assertTrue(cut[0].endswith("..."), cut[0])


if __name__ == "__main__":
    unittest.main()
