"""F22-A3, F22-A6, F22-A7, F22-A8: one page built through Skill 71 and reported as events."""
import hashlib
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import rig  # noqa: E402
from ufa.adapters.skill71 import skill71  # noqa: E402
from ufa.core.contracts import records, stand_ins  # noqa: E402
from ufa.core.contracts.interfaces import Refusal  # noqa: E402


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


if __name__ == "__main__":
    unittest.main()
