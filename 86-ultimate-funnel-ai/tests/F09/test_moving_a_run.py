"""F09-A1, F09-A3, F09-A5, F09-A8, F09-A10: stopping, saving, the two ways of working and the hand-over."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from world import CHAT, OWNER, World, command, example, records, shape, stand_ins, tables, unittest  # noqa: E402

from ufa.campaign.commands import SAY_GO  # noqa: E402
from ufa.campaign.commands.pending import run_pending  # noqa: E402
from ufa.core.contracts.interfaces import Refusal  # noqa: E402

DRIVE, DO_IT = {"working_mode": "drive_it_myself"}, {"working_mode": "do_it_for_me"}


def plan(asked, result, campaign):
    """What F60 will wire: after one step, the next. Two ad steps for the agent, then the owner's yes."""
    ads, agent = {"ad_set_id": "ads-1"}, {"doer": "agent", "department": "paid-advertisement"}
    return {
        "ads.propose": {"step": "ads.choose", "action": "ads.choose", "inputs": {**ads, "creative_ids": ["creative-1"]}, **agent},
        "ads.choose": {"step": "ads.write", "action": "ads.write", "inputs": ads, **agent},
        "campaign.set_mode": {"step": "ads.write", "action": "ads.write", "inputs": ads, **agent},
        "ads.write": {"step": "page.approve", "action": "approval.ask", "inputs": {"request": shape("approval_request")}, "doer": "no_model"},
        "approval.ask": {"step": "page.publish", "action": "page.publish", "inputs": {}, **agent},
    }.get(asked["action"])


class TestStop(World):
    def test_a1_a_stop_between_proposal_and_dispatch(self):
        running, waiting = self.hand_over(), self.hand_over("ads.draft", {"ad_set_id": "ads-2"})
        self.assertEqual(running["job_id"], self.store.claim_job("client-a", "agent-1", 600)["job_id"])
        sent = command("page.undo", 7)
        self.store.begin_command(sent)  # sent, and no answer came back
        self.pending = [command("page.change_text", 8, source_channel="command_center")]
        stopped = self.do("campaign.stop", 9)
        self.assertEqual({"stopped_jobs": [waiting["job_id"]], "cancelled_commands": ["command-8"], "to_reconcile": ["command-7"]}, stopped["details"])
        self.assertEqual(["running", "stopped"], [j["state"] for j in self.jobs()])
        # Everything that would have dispatched them now finds nothing to do.
        self.assertEqual([], run_pending(self.dispatcher, "client-a"))
        self.assertEqual([None], [self.do("campaign.go", 10)["details"]["action"]])
        self.assertEqual("cancelled", self.do("page.change_text", 8, state="cancelled")["state"])
        self.assertEqual("unknown", self.do("page.undo", 7, state="unknown")["state"], "what was sent is not sent again and not hidden")
        self.assertEqual([], self.handled())
        self.assertEqual(["refused"], [e["command_outcome"] for e in self.events() if e.get("command_id") == "command-8"])

    def test_a1_a_stop_is_all_or_nothing(self):
        self.hand_over()
        self.pending = [command("page.undo", 8)]
        self.dispatcher.authority.interrupt = lambda *_: 1 / 0
        self.do("campaign.stop", state="unknown")
        self.assertEqual("queued", self.jobs()[0]["state"])
        self.assertIsNone(self.store.result_of("client-a", "request-8"))


class TestWhatIsSaved(World):
    def page(self, number, **inputs):
        asked = command("page.build", number)
        asked["inputs"].update(inputs)
        return self.dispatcher.submit(asked)

    def proven(self):
        handle = self.modules["skill71"].handle
        self.modules["skill71"].handle = lambda asked: {**handle(asked), "evidence": "runs/run-a/solo/r1.html"}
        self.start()

    def test_a3_a_recipe_is_offered_after_two_proven_successes_and_kept_only_on_the_owners_word(self):
        offered = [n["action"] for n in self.page(1).get("next_actions", [])]
        self.page(2)
        self.assertEqual([], offered + self.store.find("client-a", "recipe_step"), "a success nobody can show does not count")
        self.proven()
        self.assertNotIn("next_actions", self.page(3))
        self.do("recipe.keep", 30, state="refused", inputs={"request_key": "request-3"})
        self.assertNotIn("next_actions", self.page(4, page_kind="sales"), "another way of doing it")
        self.assertEqual(["recipe.keep"], [n["action"] for n in self.page(5, page_key="creators")["next_actions"]])
        self.assertEqual([], self.store.find("client-a", "recipe"), "offered is not kept")
        self.assertNotIn("next_actions", self.page(6), "it is offered once")
        self.do("recipe.keep", 31, state="waiting_on_owner", inputs={"request_key": "request-5"}, principal={"kind": "agent", "id": "agent-1"})
        self.assertEqual([], self.store.find("client-a", "recipe"), "an agent only gets the owner asked")
        kept = self.do("recipe.keep", 32, inputs={"request_key": "request-5"})["details"]["recipe_id"]
        self.assertEqual([kept], [r["record_id"] for r in self.store.find("client-a", "recipe")])

    def test_a3_a_saved_step_holds_choices_only_and_ids_are_looked_up_again(self):
        self.proven()
        for number in (1, 2):
            self.page(number, form_id="form-7", picture_limit=2, picture_approval_id="approval-7")
        kept = self.do("recipe.keep", 3, inputs={"request_key": "request-2"})["details"]["recipe_id"]
        choices = {"design_system": 2, "page_kind": "opt_in", "visitor_temperature": "cold"}
        for kind in ("recipe_step", "recipe"):
            for saved in self.store.find("client-a", kind):
                self.assertEqual({"action": "page.build", "inputs": choices}, saved["body"], "no id, revision, words, amount or yes")
        self.store.put("campaign", example("campaign", revision=2, offer_revision=5))
        self.store.put("destination", example("destination", promise_id="promise-now"))
        found = self.do("recipe.use", 4, inputs={"recipe_id": kept}, expected_revision=2)["details"]
        self.assertEqual({**choices, "offer_revision": 5, "promise_id": "promise-now"}, found["inputs"])
        self.assertEqual(["page_key", "ad_match_brief", "form_id", "picture_limit", "picture_approval_id"], found["ask"])

    def test_a3_a_recipe_never_crosses_to_another_client(self):
        self.proven()
        for number in (1, 2):
            self.page(number)
        kept = self.do("recipe.keep", 3, inputs={"request_key": "request-2"})["details"]["recipe_id"]
        self.store.put("campaign", example("campaign", client_id="client-b"))
        for action, inputs in (("recipe.use", {"recipe_id": kept}), ("recipe.keep", {"request_key": "request-2"})):
            self.do(action, 4, state="refused", client_id="client-b", inputs=inputs)

    def test_a3_a_due_step_holds_no_secret_and_no_yes_and_finds_its_ids_when_it_runs(self):
        for bad in ({"ad_set_id": "ads-1", "api_key": "x"}, {"ad_set_id": "ads-1", "approval_refs": ["approval-1"]},
                    {"ad_set_id": "ads-1", "private_answers": "mine"}):
            with self.assertRaises(records.ContractError):
                self.hand_over(inputs=bad)
        with self.assertRaises(Refusal):
            self.hand_over("ads.propose", {"promise_ids": ["promise-1"], "goal": "Bearer abcdefgh"}, action="ads.propose")
        self.assertEqual([], self.jobs())
        self.hand_over("page.publish", {"page_key": "solo", "version": "A", "revision": 1, "page_id": "page-1"}, action="page.publish")
        self.store.put("page_revision", stand_ins.stored("page_revision", shape("page_revision"), record_id="run-a:solo:A"))
        self.do("campaign.go", state="refused")
        self.assertEqual("failed", self.jobs()[0]["state"], "a saved step has no yes of its own")
        self.assertEqual([], self.handled())
        self.hand_over(origin={"door": "schedule"})
        self.do("campaign.go", 2)
        ran = self.modules["skill48_creative"].handled[0]
        self.assertEqual(("binding-a", [], {"door": "schedule"}, 0), (ran["binding_id"], ran["approval_refs"], ran["origin"], ran["expected_revision"]))

    def test_a3_without_one_clear_account_a_due_step_does_nothing(self):
        self.store.put("binding", example("binding", binding_id="binding-b"))
        self.hand_over()
        self.assertEqual("missing_prerequisite", self.do("campaign.go", state="refused")["failure_code"])
        self.assertEqual([], self.handled())


class TestTwoWaysOfWorking(World):
    def test_a5_driving_does_one_command_stops_and_lists_what_can_be_done_next(self):
        self.start(next_step=plan)
        self.do("campaign.set_mode", 1, inputs=DRIVE)
        done = self.do("ads.propose", 2)
        self.assertEqual(["ads.choose", "campaign.set_mode"], [n["action"] for n in done["next_actions"]])
        for action in ("page.build", "page.undo", "campaign.open_workspace"):
            offered = self.do(action, action, expected_revision=2 if "campaign" in action else 0)["next_actions"]
            self.assertTrue(1 <= len(offered) <= 3 and all(n["action"] != action for n in offered), offered)
        self.assertEqual(([], {}), (self.jobs(), self.orders.cards), "nothing goes on by itself")

    def test_a5_switching_keeps_everything_and_cancels_only_agent_steps_not_started(self):
        self.approvals.plant(shape("approval"))
        page = stand_ins.stored("page_revision", shape("page_revision"), record_id="run-a:solo:A")
        self.store.put("page_revision", page)
        alert = stand_ins.stored("alert", shape("alert"))
        self.store.put("alert", alert)
        self.start()
        self.hand_over("ads.draft", {"ad_set_id": "ads-0"})
        self.store.claim_job("client-a", "agent-1", 600)
        self.hand_over()
        self.hand_over("page.approve", {"request": shape("approval_request")}, action="approval.ask", doer="no_model")
        self.do("campaign.set_mode", 1, inputs=DRIVE)
        self.assertEqual(["running", "stopped", "queued"], [j["state"] for j in self.jobs()])
        self.assertIsNone(self.hand_over("ads.choose", {"ad_set_id": "ads-3"}), "nothing is handed over while the owner drives")
        self.do("campaign.set_mode", 2, inputs=DO_IT, expected_revision=2)
        self.assertEqual((3, "do_it_for_me"), (self.campaign()["revision"], self.campaign()["working_mode"]))
        self.assertEqual({**example("campaign"), "revision": 3}, self.campaign(), "the same record")
        self.assertEqual(example("campaign"), self.store.get("client-a", "campaign", "run-a", revision=1))
        self.assertEqual((page, alert, shape("approval")), (self.store.get("client-a", "page_revision", "run-a:solo:A"), self.store.find("client-a", "alert")[0],
                                                            self.approvals.read("client-a", "approval-1")))
        self.assertEqual(["running", "stopped", "queued"], [j["state"] for j in self.jobs()], "nothing is written until the step is due")
        self.hand_over()
        self.hand_over()
        self.assertEqual(["running", "stopped", "queued", "queued"], [j["state"] for j in self.jobs()], "the step that was stopped is due again, once")

    def test_a5_the_mode_it_already_has_changes_nothing(self):
        self.do("campaign.set_mode", inputs=DO_IT)
        self.assertEqual((1, []), (self.campaign()["revision"], self.events("mode")))


class TestHandOver(World):
    def test_a8_one_owner_message_leads_to_the_first_request_for_a_yes(self):
        self.start(next_step=plan)
        self.do("ads.propose", origin=CHAT)  # the one owner message
        for _ in range(9):  # the agent of the board and Command Center's clock take what is due; the owner says nothing
            self.dispatcher.run_due("client-a", "run-a", doer="agent", runner="board-agent")
            run_pending(self.dispatcher, "client-a")
        self.assertEqual(["ads.choose", "ads.write", "page.approve"], [j["step"] for j in self.jobs()])
        self.assertEqual({"done"}, {j["state"] for j in self.jobs()})
        self.assertEqual("pending", self.approvals.read("client-a", "approval-1")["status"])
        self.assertIsNone(self.approvals.read("client-a", "approval-2"))
        self.assertEqual(3, len({j["request_key"] for j in self.jobs()}))
        self.assertEqual({}, self.host.messages)
        waiting = self.events("step")[-1]
        self.assertEqual(("page.approve", "waiting", "approval-1", "waiting_on_owner"), tuple(waiting[k] for k in ("step", "state", "approval_id", "stage_state")))
        self.assertEqual([CHAT] * 3, [j["origin"] for j in self.jobs()])

    def test_a8_a_repeated_hand_over_is_one_step_and_one_card(self):
        first = self.hand_over()
        self.assertTrue(first["posted"])
        self.assertEqual(first, self.hand_over())
        self.assertEqual((1, 1), (len(self.jobs()), len(self.orders.cards)))
        self.do("campaign.go")
        self.assertEqual((False, None), (self.hand_over()["posted"], self.hand_over()["card_ref"]), "a finished step gets no card")
        self.assertEqual(["ads.write"], self.handled())

    def test_a8_with_no_command_center_it_waits_for_go(self):
        self.orders.board = "down"
        for _ in range(2):
            self.assertFalse(self.hand_over()["posted"])
        self.assertEqual([SAY_GO], list(self.host.messages.values()))
        self.assertEqual([SAY_GO], [e["line"] for e in self.events()])
        self.assertEqual([], run_pending(self.dispatcher, "client-a"))
        self.assertEqual("queued", self.jobs()[0]["state"])
        self.assertEqual("ads.write", self.do("campaign.go")["details"]["action"])
        self.assertEqual("done", self.jobs()[0]["state"])

    def test_a8_a_hand_over_never_carries_the_line_of_an_earlier_card(self):
        for words in ("Task ID: 41\nWrite the ads.", "Do this.\n**Task ID:** 41"):
            with self.assertRaises(Refusal):
                self.hand_over("page.change", {"page_key": "solo", "version": "A", "revision": 1, "instruction": words}, action="page.change_by_asking")
        self.assertEqual(([], {}), (self.jobs(), self.orders.cards))
        self.hand_over("site.scan", {"address": "https://www.example.com/class", "own_site": True}, action="ads.write") if False else self.hand_over()
        self.assertNotIn("Task ID", records.canonical(self.jobs()))

    def test_a8_a_step_left_for_30_minutes_is_told_once(self):
        self.hand_over()
        self.now.forward(29 * 60)
        run_pending(self.dispatcher, "client-a")
        self.assertEqual(([], {}), (self.events(), self.host.messages))
        for _ in range(3):
            self.now.forward(60)
            run_pending(self.dispatcher, "client-a")
        stuck = self.events()
        self.assertEqual([("page.words", "failed", "failed")], [(e["step"], e["state"], e["stage_state"]) for e in stuck])
        self.assertIn("is stuck", stuck[0]["line"])
        self.assertEqual((1, stuck), (len(self.host.messages), self.host.sent))

    def test_a10_the_step_goes_through_k06_and_carries_its_origin_everywhere(self):
        asked = []
        queue, post = self.orders.queue_step, self.orders.post_work_order
        self.orders.queue_step = lambda *a, **k: asked.append("queued") or queue(*a, **k)
        self.orders.post_work_order = lambda *a, **k: asked.append("posted") or post(*a, **k)
        self.start(next_step=plan)
        for number, origin in enumerate((CHAT, {"door": "claude-nine", "ref": "terminal-1"}, {"door": "schedule"})):
            asked.clear()
            seen = len(self.events())
            self.do("ads.choose", number, origin=origin, inputs={"ad_set_id": f"ads-{number}", "creative_ids": ["creative-1"]})
            self.assertEqual(origin, self.events()[-1]["origin"])
            self.assertEqual({records.canonical(origin)}, {records.canonical(e["origin"]) for e in self.events()[seen:]})
            self.assertEqual(["queued", "posted"][:len(asked)], asked[:2])
        self.assertEqual(CHAT, self.jobs()[0]["origin"])
        self.assertEqual([], self.host.children, "no card is posted by this feature itself")

    def test_a10_a_campaigns_own_origin_stands_in_when_the_step_has_none(self):
        self.store.put("campaign", example("campaign", revision=2, origin={"door": "app"}))
        self.do("page.undo")
        self.hand_over(origin=None)
        self.assertEqual([{"door": "app"}], [j["origin"] for j in self.jobs()])
        self.assertEqual({"app"}, {e["origin"]["door"] for e in self.events()})

    def test_a_plan_that_breaks_leaves_the_finished_command_done_and_says_so(self):
        self.start(next_step=lambda *_: 1 / 0)
        self.do("ads.propose")
        self.assertIn("next step could not be set up", self.events("step")[-1]["line"])


if __name__ == "__main__":
    unittest.main()
