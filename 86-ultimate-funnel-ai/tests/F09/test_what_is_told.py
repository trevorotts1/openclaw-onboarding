"""F09-A6 and F09-A7: the open-workspace answer, the step and mode events and the cards."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from world import World, command, example, records, shape, stand_ins, unittest  # noqa: E402

from ufa.core.contracts.interfaces import NotAvailable  # noqa: E402

SENTENCE = "The app is not turned on for you yet. I can do it here."


class TestOpenWorkspace(World):
    def test_a6_the_address_is_the_one_command_center_gives(self):
        self.report = shape("access_report", app={"turned_on": True, "open_path": "/somewhere/run-a"})
        found = self.do("campaign.open_workspace")["details"]
        self.assertEqual((True, "/somewhere/run-a"), (found["app_turned_on"], found["open_path"]))
        self.assertNotIn("not turned on", found["say"])

    def test_a6_with_no_app_it_says_the_sentence_and_offers_the_campaign_view(self):
        result = self.do("campaign.open_workspace")
        self.assertEqual({"app_turned_on": False, "open_path": "/funnel-runs/run-a", "say": SENTENCE}, result["details"])
        self.assertEqual(SENTENCE, result["message"])

    def test_a6_with_no_command_center_it_says_the_sentence_and_the_run_carries_on(self):
        def out_of_reach(*_, **__):
            raise NotAvailable("no Command Center")
        reports = {"none": lambda *_, **__: None, "out of reach": out_of_reach, "unavailable": lambda *_, **__: shape("access_report", command_center="unavailable")}
        for number, (why, answer) in enumerate(reports.items()):
            self.access.answers["report"] = answer
            self.assertEqual({"app_turned_on": False, "open_path": None, "say": SENTENCE}, self.do("campaign.open_workspace", number)["details"], why)
        self.do("ads.propose", 9)
        self.assertEqual((["ads.propose"], {}, []), (self.handled(), self.host.messages, self.host.children))

    def test_a6_a_wanted_link_goes_through_the_sender_as_it_ships(self):
        for number, (code, state) in enumerate(((0, "done"), (7, "done"), (10, "done"), (8, "refused"), (9, "unknown"), (1, "unknown"))):
            self.child["exit_code"] = code
            self.do("campaign.send_link", number, state=state)
        self.assertEqual({("bash", "skills/23/scripts/send-dashboard-link.sh")}, {tuple(c["argv"]) for c in self.host.children}, "a scripted child: nothing ran")
        self.assertTrue((Path(__file__).resolve().parents[3] / "23-ai-workforce-blueprint/scripts/send-dashboard-link.sh").is_file())
        self.host.skills.clear()
        self.do("campaign.send_link", 9, state="refused")


class TestEvents(World):
    def told(self):
        return [(e["step"], e["state"]) for e in self.events("step")]

    def test_a7_every_command_has_a_start_and_an_end(self):
        self.do("ads.propose", 1)
        self.do("page.build", 2)
        self.do("campaign.open_workspace", 3)
        self.modules["skill44"].world = "refuses"
        self.do("follow_up.write", 4, state="failed")
        self.modules["skill44"].world = "no_answer"
        self.do("follow_up.write", 5, state="unknown")
        self.do("sample.wave", 6, state="refused")
        self.do("campaign.set_mode", 7, state="refused", expected_revision=9)
        write, plain = "follow_up.write", "command.run"
        self.assertEqual([("ads.propose", "now"), ("ads.propose", "done"), (plain, "now"), (plain, "done"), (plain, "now"), (plain, "done"),
                          (write, "now"), (write, "failed"), (write, "now"), (write, "waiting"), (plain, "now"), (plain, "failed"), (plain, "now"), (plain, "failed")],
                         self.told())
        self.assertEqual("ads", self.events("step")[0]["stage"], "the stage shows on the board")
        self.do("ads.propose", 1)
        self.assertEqual(14, len(self.told()), "a repeat tells nothing twice")
        self.assertEqual(self.events(), self.host.sent)

    def test_a7_only_a_queued_command_is_named_in_its_end_event(self):
        self.do("page.undo", 1)
        self.do("page.undo", 2, source_channel="command_center")
        self.assertEqual([None, None, None, "command-2"], [e.get("command_id") for e in self.events("step")])

    def test_a7_a_change_of_mode_is_one_mode_event(self):
        for door in ("chat", "command_center"):
            self.do("campaign.set_mode", source_channel=door)
        self.assertEqual([{"working_mode": "drive_it_myself"}], [e["body"] for e in self.events("mode")])

    def test_a7_one_card_for_each_kind_of_thing_and_none_for_a_page(self):
        self.store.put("creative", example("creative"))
        self.store.put("report", example("report"))
        for kind, details in (("audience_plan", {"audiences": [{"name": "Solo owners", "reason": "Half of the buyers."}]}), ("quiz", {"lines": ["Three questions"]}),
                              ("question", {"question": "Which sounds most like you?", "choices": ["I work alone", "I make videos"]})):
            self.dispatcher.register(f"{kind}.make", {"type": "object"}, lambda asked, k=kind, d=details: records.result_for(
                asked, "done", "Made.", records.time_text(self.now()), details=d, object_refs=[{"kind": k, "id": f"{k}-1"}, {"kind": k, "id": f"{k}-1"}]))
            self.do(f"{kind}.make", kind)
        self.do("ads.propose", 1)
        self.do("ads.write", 2)
        self.do("report.send", 3, approval_refs=["approval-1"], expected_revision=1)
        for number, action in enumerate(("page.build", "page.undo", "page.change_text", "page.install"), 4):
            self.do(action, number)
        cards = {c["card_kind"] + str(n): c for n, c in enumerate(self.events("card"))}
        self.assertEqual(["audience_plan0", "quiz1", "question2", "ad3", "ad4", "report5"], list(cards))
        self.assertEqual("Solo owners", cards["audience_plan0"]["content"]["audiences"][0]["name"])
        self.assertEqual(("Which sounds most like you?", ["I work alone", "I make videos"], "waiting_on_owner"),
                         (*(cards["question2"]["content"][k] for k in ("text", "choices")), cards["question2"]["state"]))
        self.assertEqual(["Outline it tonight"], cards["ad3"]["content"]["lines"])
        self.assertIn(example("creative")["approved_text"], cards["ad4"]["content"]["lines"], "the stored words, not a count")
        self.assertEqual([{"view": "creative", "file": "runs/run-a/pictures/ad-1.png"}], cards["ad4"]["pictures"])
        self.assertIn("cost per registration: spend unknown", cards["report5"]["content"]["lines"], "unknown is never nought")
        self.assertEqual({"kind": "report", "id": "report-1"}, cards["report5"]["record"])

    def test_a7_a_result_that_only_names_the_thing_in_its_details_still_gets_its_card(self):
        handle = self.modules["skill48_selection"].handle
        self.modules["skill48_selection"].handle = lambda asked: {**handle(asked), "object_refs": []}
        self.start()
        self.do("ads.propose")
        self.assertEqual([{"kind": "ad_set", "id": "ads-1"}], [c["record"] for c in self.events("card")])

    def test_a7_a_yes_carried_out_gives_the_report_one_card_not_two(self):
        self.store.put("report", example("report"))
        request = shape("approval_request", kind="report_delivery", action="report.send", object={"kind": "report", "id": "report-1", "revision": 1})
        self.approvals.plant(shape("approval", request=request))
        self.do("approval.act")
        self.assertEqual(["report"], [c["card_kind"] for c in self.events("card")])

    def test_a7_nothing_is_told_about_a_campaign_that_does_not_exist(self):
        self.do("page.undo", run_id="run-nobody")
        self.assertEqual([], self.store.events("client-a", "run-nobody"))
        self.assertEqual(0, self.store.deliver("client-a")["left"], "so it cannot hold up the events of the others")


if __name__ == "__main__":
    unittest.main()
