"""K03: the stage reporter behind F01's StageReporter interface, against its contract test and its rows."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from ufa.campaign.stages.reporter import CHECK_STEPS, LAST_STEP, STAGE_OF, STAGES, StageReporter  # noqa: E402
from ufa.core.contracts import contract_tests, records, stand_ins, tables  # noqa: E402

example = contract_tests.example
Clock = stand_ins.Clock


def step(number, step_name, state="now", **more):
    return example("step_event", event_id=f"event-{number}", step=step_name, state=state, **more)


class TestStageReporterContract(contract_tests.StageReporterContract, unittest.TestCase):
    """The frozen contract test every real stage reporter must pass."""

    def make(self):
        return StageReporter()


class TestStageTable(unittest.TestCase):
    """K03-A1: every step name in the fixed list has exactly one stage."""

    def test_the_table_names_every_step_and_nothing_else(self):
        self.assertEqual(set(tables.steps()), set(STAGE_OF), "a step added to the fixed list needs its stage row")
        for name, about in tables.steps().items():
            if about["on_board"]:
                self.assertIn(STAGE_OF[name], STAGES, name)
            else:
                self.assertIsNone(STAGE_OF[name], name)

    def test_each_on_board_step_has_one_stage_and_only_its_own(self):
        reporter = StageReporter()
        for name, about in tables.steps().items():
            stage = reporter.stage_of(name)
            self.assertEqual(STAGE_OF[name], stage, name)
            if about["on_board"]:
                self.assertIn(stage, STAGES, name)
            else:
                self.assertIsNone(stage, name)
        self.assertIsNone(reporter.stage_of("page.dream"), "a step not in the list makes no card")
        self.assertIsNone(reporter.stage_of(None))

    def test_every_stage_has_its_own_last_step_in_it(self):
        self.assertEqual(set(STAGES), set(LAST_STEP))
        for stage, last in LAST_STEP.items():
            self.assertEqual(stage, STAGE_OF[last], last)
        self.assertTrue(set(CHECK_STEPS) <= set(STAGE_OF))
        self.assertTrue(all(STAGE_OF[name] == "pages" for name in CHECK_STEPS if name.startswith("page.")))


class TestStageState(unittest.TestCase):
    """K03-A2 and K03-A3: done, waiting on the owner, and working again once the approval is decided."""

    def setUp(self):
        self.reporter = StageReporter()
        self.campaign = example("campaign")

    def add(self, event, earlier=()):
        return self.reporter.add_stage(dict(event), self.campaign, list(earlier))

    def test_done_needs_the_last_step_and_a_result_under_the_folder_or_an_https_address(self):
        for stage, last in LAST_STEP.items():
            with_result = self.add(step(1, last, "done", result_ref="runs/run-a/stage/result.json"))
            self.assertEqual(("done", stage), (with_result["stage_state"], with_result["stage"]), last)
            web = self.add(step(1, last, "done", result_ref="https://www.example.com/result"))
            self.assertEqual("done", web["stage_state"], last)
            without = self.add(step(1, last, "done"))
            self.assertNotEqual("done", without["stage_state"], last)
        early = self.add(step(1, "page.words", "done", result_ref="runs/run-a/x.md"))
        self.assertNotEqual("done", early["stage_state"], "a step that is not the last does not finish the stage")

    def test_a_result_that_is_not_a_workspace_path_or_https_address_is_refused(self):
        last = LAST_STEP["pages"]
        for bad in ("../elsewhere/x.html", "/x.html", "~x.html", "http://www.example.com/x", ""):
            with self.assertRaises(records.ContractError, msg=bad):
                self.add(step(1, last, "done", result_ref=bad))
        for bad in ({"file": "runs/run-a/x"}, [1]):
            with self.assertRaises(records.ContractError, msg=repr(bad)):
                self.add(step(1, last, "done", result_ref=bad))

    def test_an_earlier_step_that_is_done_does_not_finish_the_stage_without_a_result(self):
        events = [step(1, "page.install", "done", result_ref="runs/run-a/solo/r1.html"),
                  step(2, "page.publish", "done")]
        earlier = []
        for event in events:
            earlier.append(self.add(event, earlier))
        self.assertNotEqual("done", earlier[-1]["stage_state"])

    def test_a_stage_waiting_on_an_approval_names_it_and_works_again_once_it_is_decided(self):
        waiting = self.add(step(1, "page.approve", "waiting", approval_id="approval-1"))
        self.assertEqual("waiting_on_owner", waiting["stage_state"])
        self.assertEqual("approval-1", waiting["approval_id"])
        decided = self.add(step(2, "page.approve", "done"), [waiting])
        self.assertEqual("working", decided["stage_state"])
        self.assertNotIn("approval_id", decided)
        moved = self.add(step(3, "page.install", "now"), [waiting, decided])
        self.assertEqual("working", moved["stage_state"])

    def test_a_waiting_step_with_no_approval_is_not_waiting_on_the_owner(self):
        self.assertEqual("working", self.add(step(1, "page.install", "waiting"))["stage_state"])

    def test_failed_and_cancelled_and_checking(self):
        self.assertEqual("failed", self.add(step(1, "page.install", "failed"))["stage_state"])
        self.assertEqual("failed", self.add(step(1, "page.look", "failed"))["stage_state"])
        self.assertEqual("cancelled", self.add(step(1, "campaign.cancel", "done"))["stage_state"])
        self.assertEqual("checking", self.add(step(1, "page.look", "now"))["stage_state"])
        self.assertEqual("checking", self.add(step(1, "page.check", "now"))["stage_state"])
        self.assertEqual("checking", self.add(step(1, "pictures.check", "now"))["stage_state"])

    def test_a_finished_stage_moves_to_working_when_a_later_step_starts(self):
        publish = self.add(step(1, "page.publish", "done", result_ref="runs/run-a/solo/r1.html"))
        self.assertEqual("done", publish["stage_state"])
        undone = self.add(step(2, "page.undo", "now"), [publish])
        self.assertEqual(("pages", "working"), (undone["stage"], undone["stage_state"]))
        again = self.add(step(3, "page.publish", "done", result_ref="https://www.example.com/solo"), [publish, undone])
        self.assertEqual("done", again["stage_state"])

    def test_the_step_said_is_not_changed_and_the_input_is_not_touched(self):
        original = step(1, "page.install", "done", result_ref="runs/run-a/solo/r1.html")
        before = dict(original)
        answer = self.add(original)
        self.assertEqual(before, original)
        self.assertEqual(before, {k: answer[k] for k in before})
        self.assertEqual(("pages", "working"), (answer["stage"], answer["stage_state"]))

    def test_the_origin_is_the_steps_own_or_the_campaigns(self):
        from_chat = self.reporter.add_stage(step(1, "page.words"), example("campaign", origin={"door": "chat"}), [])
        self.assertEqual({"door": "chat"}, from_chat["origin"])
        own = self.reporter.add_stage(step(2, "page.look", origin={"door": "claude-nine"}), example("campaign", origin={"door": "chat"}), [])
        self.assertEqual({"door": "claude-nine"}, own["origin"])
        neither = self.reporter.add_stage(step(3, "page.look"), self.campaign, [])
        self.assertNotIn("origin", neither)


class TestReplay(unittest.TestCase):
    """K03-A5: the same campaign replayed from its stored steps gives the same stage states."""

    def test_the_same_stored_steps_give_the_same_stage_states(self):
        campaign = example("campaign", origin={"door": "chat"})
        given = [step(1, "offer.confirm", "now"), step(2, "pages.plan", "done", result_ref="runs/run-a/plan.json"),
                 step(3, "ads.launch", "done", result_ref="https://www.example.com/ads"),
                 step(4, "page.words", "now"), step(5, "page.look", "now"),
                 step(6, "page.approve", "waiting", approval_id="approval-1"),
                 step(7, "page.approve", "done"), step(8, "page.publish", "done", result_ref="https://www.example.com/solo")]

        def replay(events):
            reporter, earlier = StageReporter(), []
            for event in events:
                earlier.append(reporter.add_stage(dict(event), campaign, list(earlier)))
            return earlier

        first = replay(given)
        self.assertEqual(first, replay(given))
        self.assertEqual(first, replay([dict(event) for event in given]))
        self.assertEqual(["working", "done", "done", "working", "checking", "waiting_on_owner", "working", "done"],
                         [e["stage_state"] for e in first])

    def test_the_store_replays_the_same_events_into_the_same_states(self):
        campaign = example("campaign", origin={"door": "schedule"})
        given = [step(1, "page.words", "now"), step(2, "page.look", "now"),
                 step(3, "page.approve", "waiting", approval_id="approval-1"),
                 step(4, "page.approve", "done"), step(5, "page.publish", "done", result_ref="runs/run-a/solo/r1.html")]

        def through_store():
            store = stand_ins.StoreStandIn(now=Clock(), stage_reporter=StageReporter())
            store.put("campaign", campaign)
            for event in given:
                store.emit(dict(event))
            return store.events(campaign["client_id"], campaign["run_id"])

        one, two = through_store(), through_store()
        self.assertEqual(one, two)
        self.assertEqual(["working", "checking", "waiting_on_owner", "working", "done"],
                         [e["stage_state"] for e in one])
        self.assertEqual({"schedule"}, {e["origin"]["door"] for e in one})
        self.assertEqual(("pages", "done"), (one[-1]["stage"], one[-1]["stage_state"]))


class TestWorkOrders(unittest.TestCase):
    """K03-A4: with the door app or claude-nine, or the mode drive_it_myself, no work order is allowed."""

    def setUp(self):
        self.allowed = StageReporter().work_order_allowed
        self.campaign = example("campaign")

    def test_allowed_only_for_an_agent_in_do_it_for_me_through_chat_or_schedule(self):
        for door in ("chat", "schedule"):
            self.assertTrue(self.allowed(self.campaign, "agent", {"door": door}), door)
        for door in ("app", "claude-nine"):
            self.assertFalse(self.allowed(self.campaign, "agent", {"door": door}), door)
        self.assertFalse(self.allowed(example("campaign", working_mode="drive_it_myself"), "agent", {"door": "chat"}))
        self.assertFalse(self.allowed(example("campaign", working_mode="drive_it_myself"), "agent", {"door": "schedule"}))
        self.assertFalse(self.allowed(self.campaign, "no_model", {"door": "chat"}))
        self.assertFalse(self.allowed(self.campaign, "agent", {"door": "somewhere-else"}))

    def test_the_door_comes_from_the_campaign_when_the_argument_gives_none(self):
        self.assertTrue(self.allowed(example("campaign", origin={"door": "chat"}), "agent", None))
        self.assertFalse(self.allowed(example("campaign", origin={"door": "app"}), "agent", None))
        self.assertFalse(self.allowed(example("campaign", origin={"door": "claude-nine"}), "agent", None))
        self.assertTrue(self.allowed(self.campaign, "agent", None), "no door named means the chat")


if __name__ == "__main__":
    unittest.main()
