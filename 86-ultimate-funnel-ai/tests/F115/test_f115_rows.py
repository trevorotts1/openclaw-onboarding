"""F115-A1 to F115-A6: the cloud door for Skill 86.

With the app on, a campaign command is forwarded once with its original request key and the box's
store is untouched; a lost connection is followed by one status read and never a second send; with
the app off the local handler runs exactly as before; unreachable says the exact sentence and starts
no local job; no message is sent to any person; and the box's timed work is run by the app.
"""
import copy
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from f115_fixtures import (  # noqa: E402
    OWNER, FakeForwarder, LostConnection, QuietHost, RecordingLocal, Unreachable, World,
    app_result, command, records, shape, stand_ins, unittest)
from ufa.doors.cloud import RUN_BY_APP, UNREACHABLE, CloudDoor  # noqa: E402


class TestA1ForwardedOnceWithTheOriginalKey(World):
    def test_a1_one_forwarded_call_with_the_original_request_key_and_nothing_in_the_box_store(self):
        self.app_on()
        local, forwarder = RecordingLocal(self.now), FakeForwarder(self.now)
        before = self.snapshot()
        asked = command("page.undo", 1, principal=OWNER)
        result = self.door(forwarder, local).submit(asked)
        self.assertEqual("done", result["state"])
        self.assertEqual([asked], forwarder.forwards, "exactly one forwarded call, carrying the original command and key")
        self.assertEqual([], forwarder.statuses)
        self.assertEqual([], local.commands, "the box's engine ran nothing")
        self.assertEqual(before, self.snapshot(), "nothing was written to the box's store")

    def test_a1_the_forwarded_call_cannot_change_the_callers_command(self):
        self.app_on()

        def tamper(forwarded):
            forwarded["request_key"] = "tampered"
            forwarded["inputs"]["undo_point"] = 99
            return app_result(forwarded, self.now)
        forwarder = FakeForwarder(self.now, on_forward=tamper)
        asked = command("page.undo", 2)
        original = copy.deepcopy(asked)
        result = self.door(forwarder).submit(asked)
        self.assertEqual(original, asked)
        self.assertEqual("unknown", result["state"], "an answer for another request is not handed back as this one's")

    def test_a1_a_refusal_from_the_app_comes_back_as_it_is(self):
        self.app_on()

        def refused(forwarded):
            return records.result_for(forwarded, "refused", "It has changed since you last saw it.",
                                      records.time_text(self.now()), failure_code="stale_revision",
                                      retry="after_fresh_diff", recovery_action="Look at the present version first.",
                                      prior_version=0, observed_version=3)
        result = self.door(FakeForwarder(self.now, on_forward=refused)).submit(command("page.undo", 3))
        self.assertEqual(("refused", "stale_revision", 3), (result["state"], result["failure_code"], result["observed_version"]))


class TestA2LostConnectionReadsStatus(World):
    def test_a2_the_status_answer_is_handed_back_and_nothing_is_sent_twice(self):
        self.app_on()
        forwarder = FakeForwarder(self.now, on_forward=LostConnection("answer lost"),
                                  on_status=lambda key: app_result(command("page.undo", 1), self.now))
        local, before = RecordingLocal(self.now), self.snapshot()
        result = self.door(forwarder, local).submit(command("page.undo", 1))
        self.assertEqual("done", result["state"])
        self.assertEqual(1, len(forwarder.forwards))
        self.assertEqual(["request-1"], forwarder.statuses)
        self.assertEqual([], local.commands)
        self.assertEqual(before, self.snapshot())

    def test_a2_with_no_status_answer_the_outcome_stays_unknown_after_one_read(self):
        self.app_on()
        local = RecordingLocal(self.now)
        forwarder = FakeForwarder(self.now, on_forward=LostConnection("answer lost"), on_status=None)
        result = self.door(forwarder, local).submit(command("page.undo", 2))
        self.assertEqual(("unknown", "unknown_outcome", "after_reconcile"),
                         (result["state"], result["failure_code"], result["retry"]))
        self.assertEqual((1, ["request-2"]), (len(forwarder.forwards), forwarder.statuses))
        self.assertEqual([], local.commands)

    def test_a2_a_status_read_that_also_fails_still_sends_nothing_twice(self):
        self.app_on()
        forwarder = FakeForwarder(self.now, on_forward=TimeoutError("timed out"), on_status=Unreachable("still down"))
        result = self.door(forwarder).submit(command("page.undo", 3))
        self.assertEqual("unknown", result["state"])
        self.assertEqual((1, 1), (len(forwarder.forwards), len(forwarder.statuses)))


class TestA3AppOffBehavesAsBefore(World):
    def test_a3_with_the_app_off_the_local_handler_runs_once_and_nothing_is_forwarded(self):
        local, forwarder = RecordingLocal(self.now), FakeForwarder(self.now)
        asked = command("campaign.set_mode", 1)
        result = self.door(forwarder, local).submit(asked)
        self.assertEqual(result, app_result(asked, self.now, message="Done here."))
        self.assertEqual([asked], local.commands)
        self.assertEqual(([], []), (forwarder.forwards, forwarder.statuses))

    def test_a3_with_no_report_at_all_the_box_still_runs_it_itself(self):
        local = RecordingLocal(self.now)
        door = CloudDoor(local=local, forwarder=FakeForwarder(self.now), now=self.now)
        self.assertEqual("done", door.submit(command("page.undo", 1))["state"])
        self.assertEqual(1, len(local.commands))


class TestA4Unreachable(World):
    def test_a4_the_exact_sentence_is_said_and_no_local_job_starts(self):
        self.app_on()
        local = RecordingLocal(self.now)
        forwarder = FakeForwarder(self.now, on_forward=Unreachable("down"), on_status=None)
        before = self.snapshot()
        result = self.door(forwarder, local).submit(command("page.undo", 1))
        self.assertEqual(UNREACHABLE, result["message"])
        self.assertEqual("The app cannot be reached right now. Your work is saved there. Try again in a few minutes.",
                         result["message"])
        self.assertEqual(("refused", "unavailable"), (result["state"], result["failure_code"]))
        self.assertEqual([], local.commands)
        self.assertEqual(before, self.snapshot(), "no local job, event or answer was started")

    def test_a4_a_plain_connection_failure_is_unreachable_too(self):
        self.app_on()
        forwarder = FakeForwarder(self.now, on_forward=ConnectionError("refused"), on_status=None)
        result = self.door(forwarder).submit(command("campaign.set_mode", 1))
        self.assertEqual((UNREACHABLE, "refused"), (result["message"], result["state"]))

    def test_a4_with_no_forwarder_at_all_the_sentence_is_said(self):
        self.app_on()
        result = CloudDoor(local=RecordingLocal(self.now), access=self.access, store=self.store,
                           now=self.now).submit(command("page.undo", 1))
        self.assertEqual(UNREACHABLE, result["message"])


class TestA5NoMessageToAnyPerson(World):
    def test_a5_no_path_sends_a_message(self):
        self.app_on()
        doors = [self.door(FakeForwarder(self.now)),
                 self.door(FakeForwarder(self.now, on_forward=Unreachable("down"), on_status=None)),
                 self.door(FakeForwarder(self.now, on_forward=LostConnection("lost"), on_status=None))]
        for number, door in enumerate(doors, 1):
            door.submit(command("page.undo", number))
            door.timed_work("client-a", "run-a", binding_id="binding-a")
        self.assertEqual({}, self.host.messages)
        self.assertEqual([], self.host.children)


class TestA6TimedWorkIsRunByTheApp(World):
    def test_a6_with_the_app_on_no_local_run_no_forwarded_call_and_the_answer_says_so(self):
        self.app_on()
        ran = []
        forwarder, before = FakeForwarder(self.now), self.snapshot()
        answer = self.door(forwarder).timed_work("client-a", "run-a", binding_id="binding-a",
                                                 local_timed=lambda *a: ran.append(a))
        self.assertEqual({"state": "run_by_app", "app_turned_on": True, "ran": [], "message": RUN_BY_APP}, answer)
        self.assertIn("run by the app", answer["message"])
        self.assertEqual([], ran)
        self.assertEqual(([], []), (forwarder.forwards, forwarder.statuses))
        self.assertEqual(before, self.snapshot())

    def test_a6_with_the_app_off_the_local_timed_work_runs_as_before(self):
        ran = []
        answer = self.door().timed_work("client-a", "run-a", binding_id="binding-a",
                                        local_timed=lambda client, run: ran.append((client, run)) or {"ran": ["health_check"]})
        self.assertEqual([("client-a", "run-a")], ran)
        self.assertEqual({"ran": ["health_check"]}, answer)


class TestWhoIsOn(World):
    def test_the_move_stamp_decides_when_there_is_one(self):
        campaign = self.store.get("client-a", "campaign", "run-a")
        stamp = records.new("stored_record", **{key: campaign[key] for key in records.SCOPE}, kind="campaign_move",
                            record_id="run-a", revision=1,
                            body={"state": "moved", "from": "box", "to": "app",
                                  "digest": "a" * 64, "exported_at": "2026-12-22T14:30:00Z",
                                  "at": "2026-12-22T14:30:00Z"})
        self.store.put("campaign_move", stamp)
        door = self.door()
        self.assertTrue(door.is_app_on("client-a", "run-a", "binding-a"), "the report says off, the stamp says the app holds it")
        result = door.submit(command("page.undo", 1))
        self.assertEqual("done", result["state"])

    def test_a_command_that_breaks_its_contract_is_refused_before_any_call(self):
        self.app_on()
        forwarder = FakeForwarder(self.now)
        with self.assertRaises(records.ContractError):
            self.door(forwarder).submit({"action": "page.undo"})
        self.assertEqual([], forwarder.forwards)


if __name__ == "__main__":
    unittest.main()
