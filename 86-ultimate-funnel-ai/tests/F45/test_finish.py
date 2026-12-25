"""F45: Finish, promote and verify — the feature's own tests.

Standard library only; no network (the page reader is a fake), no browser, no model, no credential.
Rows: F45-A1 (no fake 99/1 ending, no mid-test percentage reset, no unproven selectors, no
self-authorized publish), F45-A2 (unknown outcome must reconcile before retry), F45-A3 (winner
becomes the new Version A, the result is written once to the client's own learning ledger, the next
idea offered is the ledger's pick, and no new test starts without the owner's yes).
"""
from __future__ import annotations

import copy
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

from support import (CUTOFF, CODE, FakeSkill06, RecordingLedger, World, decision_record, ex,
                     method_proof, page_body, shape, split_run_record, SKILL)

from ufa.core.contracts import contract_tests, interfaces, records, stand_ins, tables, validate  # noqa: E402
from ufa.core.contracts.interfaces import NotAvailable, Refusal  # noqa: E402
from ufa.experiments.finish import (ACTION_END, ACTION_OPERATOR, ACTION_PROMOTE, ACTIONS, Finish,
                                    INPUT_SCHEMAS, PATHS, PATH_END, PATH_OPERATOR_REQUIRED, PATH_PROMOTE)  # noqa: E402
from ufa.experiments.finish import finish as finish_module  # noqa: E402


def stored_alert(world, page_key="solo", state="open"):
    record = records.new("stored_record", **{key: world.experiment[key] for key in records.SCOPE},
                         kind="alert", record_id=f"run-a:slow_page:{page_key}", revision=1,
                         body=shape("alert", page_key=page_key, state=state, repeat_key=f"slow_page:{page_key}"))
    return world.store.put("alert", record)


def stored_lock(world, page_key="solo"):
    record = records.new("stored_record", **{key: world.experiment[key] for key in records.SCOPE},
                         kind="recovery_restore_lock", record_id=f"run-a:{page_key}", revision=1,
                         body={"page_key": page_key, "locked": True, "reason": "failed restore",
                               "locked_at": records.time_text(world.now())})
    return world.store.put("recovery_restore_lock", record)


class Base(unittest.TestCase):
    def result(self, answer):
        return records.check("result", answer)

    def promoted(self, **world_changes):
        world = World(self, **world_changes)
        end = world.ready(**{k: v for k, v in world_changes.items() if k in ("verdict", "keep")})
        self.assertEqual("done", end["state"], end)
        return world



# =====================================================================================================
# F45-A1 — cohort cutoff is separate from public traffic; no fake 99/1 ending; no mid-test percentage
# reset; no unproven browser selectors; no self-authorized publish
# =====================================================================================================
class TestCohortCutoffIsSeparate(Base):
    def test_end_freezes_the_cohort_without_touching_public_traffic(self):
        world = World(self)
        destination_before = world.latest("destination", "destination-1")
        split_before = world.latest("split_run", "run-a:experiment-1")
        revisions_before = [world.latest("page_revision", "run-a:solo:A"),
                            world.latest("page_revision", "run-a:solo:B")]
        answer = self.result(world.end())
        self.assertEqual("done", answer["state"], answer)
        self.assertEqual({"path": PATH_END, "experiment_id": "experiment-1", "page_key": "solo",
                          "cohort_cutoff": CUTOFF, "experiment_state": "closed_to_analysis",
                          "traffic_changed": False, "already": False}, answer["details"])
        self.assertEqual([{"kind": "experiment", "id": "experiment-1", "revision": 2}], answer["object_refs"])
        self.assertEqual((1, 2), (answer["prior_version"], answer["observed_version"]))
        experiment = world.latest("experiment", "experiment-1")
        self.assertEqual(("closed_to_analysis", 2), (experiment["state"], experiment["revision"]))
        cohort = world.latest("test_cohort", "run-a:experiment-1")["body"]
        self.assertEqual({"experiment_id": "experiment-1", "page_key": "solo", "cohort_cutoff": CUTOFF,
                          "frozen_at": records.time_text(world.now()), "source": "schedule",
                          "traffic_unchanged": True, "public_traffic": "unchanged"}, cohort)
        self.assertEqual(destination_before, world.latest("destination", "destination-1"))
        self.assertEqual(split_before, world.latest("split_run", "run-a:experiment-1"))
        self.assertEqual(revisions_before, [world.latest("page_revision", "run-a:solo:A"),
                                            world.latest("page_revision", "run-a:solo:B")])
        self.assertEqual([], world.skill06.calls, "freezing the cohort never calls Skill 6 or touches the split")
        self.assertEqual([], world.page.calls)

    def test_a_mid_test_cutoff_reset_is_refused_and_the_frozen_cutoff_stands(self):
        world = World(self)
        self.assertEqual("done", world.end()["state"])
        before = world.raw_state()
        reset = self.result(world.end(cutoff="2026-12-22T13:00:00Z"))
        self.assertEqual(("refused", "conflict", "after_fresh_diff"), (reset["state"], reset["failure_code"], reset["retry"]))
        self.assertIn("reset", reset["message"])
        self.assertEqual(before, world.raw_state(), "a second cutoff writes nothing")
        again = self.result(world.end())
        self.assertEqual(("done", True, PATH_END, False), (again["state"], again["details"]["already"],
                                                           again["details"]["path"], again["details"]["traffic_changed"]))
        self.assertEqual(2, world.latest("experiment", "experiment-1")["revision"], "an idempotent repeat writes nothing")
        self.assertEqual([], world.skill06.calls)

    def test_cutoff_must_be_a_real_past_moment_of_this_test(self):
        world = World(self)
        future = self.result(world.end(cutoff="2026-12-22T15:00:00Z"))
        self.assertEqual(("refused", "invalid_input"), (future["state"], future["failure_code"]))
        before_start = self.result(world.end(cutoff="2026-12-01T00:00:00Z"))
        self.assertEqual(("refused", "invalid_input"), (before_start["state"], before_start["failure_code"]))
        self.assertIsNone(world.latest("test_cohort", "run-a:experiment-1"))
        self.assertEqual("collecting", world.latest("experiment", "experiment-1")["state"])
        planned = World(self, experiment_changes={"state": "planned"})
        not_started = self.result(planned.end())
        self.assertEqual(("refused", "conflict", "after_fresh_diff"),
                         (not_started["state"], not_started["failure_code"], not_started["retry"]))

    def test_public_traffic_changes_only_on_promote_after_an_owner_yes(self):
        world = World(self)
        world.end()
        world.approve()
        world.give_decision("recommend_b")
        world.serve("B")
        no_yes = self.result(world.promote(approved=False))
        self.assertEqual("refused", no_yes["state"])
        self.assertEqual([], world.skill06.calls)
        self.assertEqual("closed_to_analysis", world.latest("experiment", "experiment-1")["state"])
        done = self.result(world.promote())
        self.assertEqual("done", done["state"], done)
        self.assertEqual("verified", world.latest("experiment", "experiment-1")["state"])

    def test_promote_refuses_until_the_cohort_is_frozen(self):
        world = World(self, store_decision=True)
        world.approve()
        before = world.raw_state()
        answer = self.result(world.promote())
        self.assertEqual(("refused", "missing_prerequisite", "after_fresh_diff"),
                         (answer["state"], answer["failure_code"], answer["retry"]))
        self.assertIn("cohort", answer["message"])
        self.assertEqual(before, world.raw_state())
        self.assertEqual([], world.skill06.calls)
        self.assertEqual([], world.ledger.added)


class TestNoFakeEndingOrUnprovenSelectors(Base):
    def test_percentage_fields_are_refused_by_the_typed_promote_schema(self):
        world = World(self)
        world.ready()
        before = world.raw_state()
        for extra in ({"control_traffic": 99}, {"variant_traffic": 1}, {"share": 99},
                      {"percentages": [99, 1]}, {"selector": "#end-split"}):
            with self.assertRaises(records.ContractError, msg=str(extra)) as caught:
                world.promote(**extra)
            self.assertTrue(any(problem.where.startswith("inputs.") for problem in caught.exception.problems))
        self.assertEqual(before, world.raw_state())
        self.assertEqual([], world.skill06.calls)
        self.assertEqual([], world.ledger.added)

    def test_a_split_stored_at_99_over_1_is_refused_not_ended(self):
        for changes in ({"allocation": "weighted", "control_traffic": 99, "variant_traffic": 1},
                        {"allocation": "even", "control_traffic": 99, "variant_traffic": 1},
                        {"allocation": "even", "control_traffic": 50, "variant_traffic": 50, "share": "99/1"}):
            world = World(self, split_changes=changes)
            world.ready()
            before = world.raw_state()
            answer = self.result(world.promote())
            self.assertEqual(("refused", "conflict", "after_reconcile"),
                             (answer["state"], answer["failure_code"], answer["retry"]), changes)
            self.assertIn("99/1", answer["message"])
            self.assertEqual(before, world.raw_state(), "no record is written and nothing is sent")
            self.assertEqual([], world.skill06.calls)
            self.assertEqual([], world.ledger.added)
            self.assertEqual("closed_to_analysis", world.latest("experiment", "experiment-1")["state"])

    def test_only_one_supported_operation_is_sent_with_no_selector_or_percentage(self):
        world = World(self)
        world.ready()
        answer = self.result(world.promote())
        self.assertEqual("done", answer["state"], answer)
        calls = world.skill_split_calls()
        self.assertEqual(1, len(calls), "exactly one Skill 6 call")
        self.assertEqual(["convert_flow.split_step"], [call["action"] for call in world.skill06.calls])
        call = calls[0]
        self.assertEqual("funnels.split_finish", call["inputs"]["operation"])
        operations = call["inputs"]["operation_inputs"]
        intake = SKILL.parent / "06-ghl-install-pages/tools"
        with mock.patch.object(sys, "path", [str(intake), *sys.path]):
            from playwright_recipes.intake import FIELDS
        self.assertEqual(FIELDS["funnels.split_finish"] | {"start_url"}, set(operations), "exactly what Skill 6's own intake takes")
        self.assertEqual(("funnel-1", "step-1", "page-1", "page-2", "B"),
                         (operations["funnel_id"], operations["step_id"], operations["control_page_id"],
                          operations["variant_page_id"], operations["keep"]))
        self.assertEqual(64, len(operations["loser_stored_sha256"]))
        lowered = {key.lower() for key in operations}
        self.assertFalse(any(any(word in key for word in ("selector", "percent", "traffic", "share"))
                             for key in lowered))
        self.assertNotIn("page.publish", [call["action"] for call in world.skill06.calls])

    def test_with_no_approved_capture_nothing_is_sent_and_the_owner_gets_the_by_hand_steps(self):
        world = World(self, capture=False)
        world.host.keep_file("client-a", "run-a", "split/experiment-2/split-finish-capture.json", b"{}")  # another test's own
        world.ready()
        answer = self.result(world.promote())
        self.assertEqual(("waiting_on_owner", PATH_OPERATOR_REQUIRED), (answer["state"], answer["details"]["path"]))
        self.assertEqual([], world.skill06.calls)
        self.assertIsNone(world.latest("test_finish", "run-a:experiment-1"))

    def test_skill6_by_hand_answer_becomes_the_typed_operator_required_path(self):
        world = World(self)
        world.ready()
        world.skill06.behavior = "by_hand"
        destination_before = world.latest("destination", "destination-1")
        revisions_before = [world.latest("page_revision", "run-a:solo:A"),
                            world.latest("page_revision", "run-a:solo:B")]
        answer = self.result(world.promote())
        self.assertEqual(("waiting_on_owner", None, "after_owner"),
                         (answer["state"], answer["failure_code"], answer["retry"]))
        self.assertEqual(PATH_OPERATOR_REQUIRED, answer["details"]["path"])
        self.assertTrue(answer["details"]["steps"])
        self.assertTrue(all(isinstance(step, str) and step for step in answer["details"]["steps"]))
        self.assertEqual(answer["details"]["steps"], answer["details"]["by_hand"])
        self.assertFalse(answer["details"]["traffic_changed"])
        self.assertEqual(1, len(world.skill_split_calls()), "no other selector or operation is tried")
        self.assertEqual(destination_before, world.latest("destination", "destination-1"))
        self.assertEqual(revisions_before, [world.latest("page_revision", "run-a:solo:A"),
                                            world.latest("page_revision", "run-a:solo:B")])
        self.assertIsNone(world.latest("release", "release-1"))
        self.assertEqual("closed_to_analysis", world.latest("experiment", "experiment-1")["state"])
        self.assertEqual([], world.ledger.added)
        finish = world.latest("test_finish", "run-a:experiment-1")
        self.assertEqual(("operator_required", 2), (finish["body"]["state"], finish["revision"]))

    def test_operator_required_action_gives_exact_by_hand_steps_and_writes_nothing(self):
        world = World(self)
        before = world.raw_state()
        answer = self.result(world.operator_required(keep="B"))
        self.assertEqual(("waiting_on_owner", "after_owner"),
                         (answer["state"], answer["retry"]))
        details = answer["details"]
        self.assertEqual(PATH_OPERATOR_REQUIRED, details["path"])
        self.assertEqual(("experiment-1", "solo", "B"),
                         (details["experiment_id"], details["page_key"], details["keep"]))
        text = " ".join(details["steps"])
        self.assertIn("99/1", text)
        self.assertIn("Edit page id is version B's page id (page-2)", text)
        self.assertIn("ends the split test", text)
        self.assertIn("version A's page leaves this step at once", text)
        self.assertIn("today's date", text)
        self.assertFalse(details["traffic_changed"])
        self.assertEqual(before, world.raw_state(), "the by-hand path writes nothing")
        self.assertEqual([], world.skill06.calls)
        keep_a = self.result(world.operator_required(keep="A"))
        self.assertIn("(page-1)", " ".join(keep_a["details"]["steps"]))


class TestNoSelfAuthorizedPublishOrAutoMode(Base):
    def refused(self, *, approve_kwargs=None, approved=True, approve=True):
        world = World(self)
        self.assertEqual("done", world.end()["state"])
        if approve:
            world.approve(**(approve_kwargs or {}))
        world.give_decision("recommend_b")
        world.serve("B")
        before = world.raw_state()
        answer = self.result(world.promote(approved=approved))
        self.assertEqual("refused", answer["state"], answer)
        self.assertEqual("not_authorized", answer["failure_code"], answer)
        self.assertEqual("after_owner", answer["retry"], answer)
        self.assertTrue(answer["recovery_action"])
        self.assertEqual([], world.skill06.calls, "no Skill 6 call without a current owner yes")
        self.assertEqual([], world.ledger.added)
        self.assertEqual("closed_to_analysis", world.latest("experiment", "experiment-1")["state"])
        self.assertEqual(before, world.raw_state())
        return world, answer

    def test_no_yes_no_promotion(self):
        world, _ = self.refused(approved=False)
        self.assertIsNotNone(world.latest("destination", "destination-1"))

    def test_a_pending_revoked_or_wrong_yes_is_refused(self):
        for status in ("pending", "revoked", "changes_requested", "expired", "superseded"):
            self.refused(approve_kwargs={"status": status})

    def test_a_yes_for_another_action_object_or_route_is_refused(self):
        self.refused(approve_kwargs={"action": "split.start"})
        self.refused(approve_kwargs={"action": "page.publish", "kind": "publish"})
        self.refused(approve_kwargs={"object_ref": {"kind": "experiment", "id": "experiment-1", "revision": 1}})
        self.refused(approve_kwargs={"object_ref": {"kind": "experiment", "id": "experiment-2", "revision": 2}})
        self.refused(approve_kwargs={"expires_at": "2026-12-22T14:00:00Z"})
        self.refused(approve_kwargs={"expires_at": "2026-12-22T14:30:00Z"})

    def test_promotion_never_calls_page_publish(self):
        world = World(self)
        world.ready()
        answer = self.result(world.promote())
        self.assertEqual("done", answer["state"], answer)
        self.assertEqual(["convert_flow.split_step"], [call["action"] for call in world.skill06.calls])
        self.assertNotIn("page.publish", [call["action"] for call in world.skill06.calls])
        self.assertEqual(1, len(world.skill_split_calls()))

    def test_auto_mode_is_disabled_without_an_independently_verified_method(self):
        world = World(self)
        world.ready()
        before = world.raw_state()
        answer = self.result(world.promote(mode="auto"))
        self.assertEqual(("waiting_on_owner", "after_owner"),
                         (answer["state"], answer["retry"]))
        self.assertEqual(PATH_OPERATOR_REQUIRED, answer["details"]["path"])
        self.assertTrue(answer["details"]["auto_disabled"])
        self.assertIn("independently verified", answer["details"]["reason"])
        self.assertEqual(before, world.raw_state())
        self.assertEqual([], world.skill06.calls)
        self.assertEqual([], world.ledger.added)
        # an incomplete proof still leaves auto off
        experiment = world.latest("experiment", "experiment-1")
        world.store.put("finish_method_proof", method_proof(experiment, restore_verified=False))
        partial = self.result(world.promote(mode="auto", command_id="command-3", request_key="request-3"))
        self.assertEqual("waiting_on_owner", partial["state"])
        self.assertTrue(partial["details"]["auto_disabled"])
        self.assertEqual([], world.skill06.calls)
        # an independently verified method recorded for this run turns auto on, but a yes is still checked
        world.store.put("finish_method_proof", records.new(
            "stored_record", **{key: experiment[key] for key in records.SCOPE},
            kind="finish_method_proof", record_id="run-a:experiment-2", revision=1,
            body={"verified": True, "proven_live": True, "restore_verified": True,
                  "expires_at": "2027-01-01T00:00:00Z"}))
        no_yes = self.result(world.promote(mode="auto", approved=False, command_id="command-4", request_key="request-4"))
        self.assertEqual(("refused", "not_authorized"), (no_yes["state"], no_yes["failure_code"]))
        done = self.result(world.promote(mode="auto", command_id="command-5", request_key="request-5"))
        self.assertEqual("done", done["state"], done)
        self.assertEqual(["convert_flow.split_step"], [call["action"] for call in world.skill06.calls])
        self.assertNotIn("page.publish", [call["action"] for call in world.skill06.calls])
        self.assertEqual(1, len(world.ledger.added))

    def test_auto_mode_stays_off_when_the_proof_expiry_is_missing_or_malformed(self):
        cases = [("missing", True, None), ("null", False, None), ("number", False, 1798761600),
                 ("garbage", False, "not-a-time"), ("bad-format", False, "2027-01-01"),
                 ("expired", False, "2026-12-22T14:30:00Z")]
        for label, drop, expires in cases:
            with self.subTest(label=label):
                world = World(self)
                world.ready()
                proof = method_proof(world.latest("experiment", "experiment-1"))
                if drop:
                    del proof["body"]["expires_at"]
                else:
                    proof["body"]["expires_at"] = expires
                world.store.put("finish_method_proof", proof)
                before = world.raw_state()
                answer = self.result(world.promote(mode="auto"))
                self.assertEqual(("waiting_on_owner", "after_owner"), (answer["state"], answer["retry"]))
                self.assertEqual(PATH_OPERATOR_REQUIRED, answer["details"]["path"])
                self.assertTrue(answer["details"]["auto_disabled"])
                self.assertEqual(before, world.raw_state())
                self.assertEqual([], world.skill06.calls)
                self.assertEqual([], world.ledger.added)

# =====================================================================================================
# F45-A2 — an unknown outcome is stored and reconciled by reading the live page before any retry
# =====================================================================================================
class TestUnknownOutcomeReconcilesBeforeRetry(Base):
    def test_unknown_is_recorded_then_reconciled_without_resending(self):
        world = World(self)
        world.ready()
        destination_before = world.latest("destination", "destination-1")
        world.skill06.behavior = "unknown"
        first = self.result(world.promote(command_id="command-2", request_key="request-2"))
        self.assertEqual(("unknown", "unknown_outcome", "after_reconcile"),
                         (first["state"], first["failure_code"], first["retry"]))
        self.assertEqual(1, len(world.skill_split_calls()))
        self.assertEqual("closed_to_analysis", world.latest("experiment", "experiment-1")["state"])
        finish = world.latest("test_finish", "run-a:experiment-1")
        self.assertEqual(("unknown", 2), (finish["body"]["state"], finish["revision"]))
        release = world.latest("release", "release-1")
        self.assertEqual(("unknown", 1, 1, 2), (release["state"], release["revision"],
                                                release["expected_version"], release["observed_version"]))
        self.assertEqual(world.bodies["A"]["html_file"], release["restore_ref"])
        self.assertEqual(destination_before, world.latest("destination", "destination-1"))
        self.assertIsNone(world.store.get("client-a", "page_revision", "run-a:solo:A", revision=2))
        self.assertEqual([], world.ledger.added)
        evidence = json.loads(world.host.fetch_file("client-a", "run-a", first["evidence"]).decode("utf-8"))
        self.assertEqual("unknown", evidence["child_state"])

        # Retry while the live page still serves version A: reconcile refuses and sends nothing again.
        world.skill06.behavior = "done"
        world.serve("A")
        state_before = world.raw_state()
        second = self.result(world.promote(command_id="command-3", request_key="request-3"))
        self.assertEqual(("refused", "conflict", "after_reconcile"),
                         (second["state"], second["failure_code"], second["retry"]))
        self.assertIn("unknown", second["message"])
        self.assertEqual(state_before, world.raw_state())
        self.assertEqual(1, len(world.skill_split_calls()), "the request was not sent again")
        self.assertEqual([], world.ledger.added)

        # The owner settles the split: the live page now serves the kept version, so reconcile promotes.
        world.serve("B")
        third = self.result(world.promote(command_id="command-4", request_key="request-4"))
        self.assertEqual("done", third["state"], third)
        self.assertEqual(1, len(world.skill_split_calls()), "split_finish was never sent a second time")
        self.assertEqual(PATH_PROMOTE, third["details"]["path"])
        self.assertEqual({"revision": 2, "page_id": "page-2"}, third["details"]["new_version_a"])
        self.assertTrue(third["details"]["verified"])
        self.assertEqual(1, len(world.ledger.added))
        self.assertEqual("verified", world.latest("experiment", "experiment-1")["state"])
        release = world.latest("release", "release-1")
        self.assertEqual(("verified", 2), (release["state"], release["revision"]))
        finish = world.latest("test_finish", "run-a:experiment-1")
        self.assertEqual(("verified", True, "B1", 4),
                         (finish["body"]["state"], finish["body"]["ledger_written"],
                          finish["body"]["next_idea"], finish["revision"]))
        reconciled = json.loads(world.host.fetch_file("client-a", "run-a", third["evidence"]).decode("utf-8"))
        self.assertTrue(reconciled["reconciled"])
        self.assertTrue(reconciled["reconciliation"]["verified"])

    def test_the_same_request_key_returns_unknown_and_a_fresh_key_reconciles(self):
        world = World(self)
        self.assertEqual("done", world.end()["state"])
        world.approve()
        world.give_decision("recommend_b")
        world.serve("B")
        dispatcher = stand_ins.DispatcherStandIn(world.store, now=world.now)
        world.finish.register_with(dispatcher)
        inputs = world.promote_inputs()
        world.skill06.behavior = "unknown"
        command = world.command("finish.promote", inputs, approval_refs=["approval-1"],
                                command_id="command-2", request_key="request-2")
        first = self.result(dispatcher.submit(command))
        self.assertEqual(("unknown", "unknown_outcome"), (first["state"], first["failure_code"]))
        self.assertEqual(1, len(world.skill_split_calls()))
        world.skill06.behavior = "done"
        world.serve("B")
        repeat = world.command("finish.promote", inputs, approval_refs=["approval-1"],
                               command_id="command-3", request_key="request-2")
        again = self.result(dispatcher.submit(repeat))
        self.assertEqual(first, again, "the same request key returns the stored unknown Result")
        self.assertEqual(1, len(world.skill_split_calls()), "no resend under the same request key")
        fresh = world.command("finish.promote", inputs, approval_refs=["approval-1"],
                              command_id="command-4", request_key="request-3")
        third = self.result(dispatcher.submit(fresh))
        self.assertEqual("done", third["state"], third)
        self.assertEqual(1, len(world.skill_split_calls()), "reconciliation promoted without resending split_finish")
        self.assertEqual(1, len(world.ledger.added))
        self.assertEqual(third, dispatcher.submit(world.command(
            "finish.promote", inputs, approval_refs=["approval-1"], expected_revision=2,
            command_id="command-5", request_key="request-3")))


# =====================================================================================================
# F45-A3 — the winner becomes the new Version A; the result is written once to the ledger; next idea
# comes from the ledger; no new test starts without the owner's yes
# =====================================================================================================
class TestWinnerBecomesVersionA(Base):
    def test_winner_b_becomes_new_version_a_and_the_page_reads_back(self):
        world = World(self)
        world.ready()
        original_a = world.store.get("client-a", "page_revision", "run-a:solo:A", revision=1)
        original_b = world.store.get("client-a", "page_revision", "run-a:solo:B", revision=1)
        original_destination = copy.deepcopy(world.latest("destination", "destination-1"))
        decision = world.decision
        answer = self.result(world.promote())
        self.assertEqual("done", answer["state"], answer)
        details = answer["details"]
        self.assertEqual({"path": PATH_PROMOTE, "experiment_id": "experiment-1", "page_key": "solo",
                          "kept": "B", "winner_version": "B",
                          "new_version_a": {"revision": 2, "page_id": "page-2"},
                          "release_id": "release-1", "verified": True,
                          "read_back_at": records.time_text(world.now()), "ledger_written": True,
                          "next_idea": "B1",
                          "next_test": {"idea": "B1", "started": False, "requires_owner_yes": True}}, details)
        self.assertEqual([{"kind": "experiment", "id": "experiment-1", "revision": 3},
                          {"kind": "release", "id": "release-1", "revision": 1},
                          {"kind": "page", "id": "run-a:solo:A", "revision": 2}], answer["object_refs"])
        self.assertEqual((2, 3), (answer["prior_version"], answer["observed_version"]))
        self.assertIn("tests/experiment-1/", answer["evidence"])
        self.assertTrue(answer["evidence"].endswith("verified.json"))

        # the winner's bytes are stored as version A, revision 2, on its own files
        new_a = world.latest("page_revision", "run-a:solo:A")
        self.assertEqual((2, "A", None, 1, False),
                         (new_a["revision"], new_a["body"]["version"], new_a["body"]["version_b"],
                          new_a["body"]["undo_point"], new_a["body"]["needs_look"]))
        self.assertEqual(CODE["B"].encode("utf-8"), world.host.fetch_file("client-a", "run-a", new_a["body"]["html_file"]))
        self.assertEqual(CODE["B"].encode("utf-8"), world.host.fetch_file("client-a", "run-a", new_a["body"]["paste_ready_file"]))
        winner = world.bodies["B"]
        for field in ("page_key", "page_kind", "visitor_temperature", "promise_id", "pictures", "copy_revision",
                      "creative_ids", "form_id", "scripts", "destination_id", "design_system", "design_record",
                      "look_receipt"):
            self.assertEqual(winner[field], new_a["body"][field], field)
        self.assertEqual(original_a, world.store.get("client-a", "page_revision", "run-a:solo:A", revision=1),
                         "the old Version A stays stored")
        self.assertEqual(original_b, world.store.get("client-a", "page_revision", "run-a:solo:B", revision=1),
                         "the winner's B revision stays stored too")

        # the destination's Version A now names the new A; B is gone until a new B is built
        destination = world.latest("destination", "destination-1")
        self.assertEqual(2, destination["revision"])
        solo = next(page for page in destination["pages"] if page["page_key"] == "solo")
        self.assertEqual([{"version": "A", "revision": 2, "page_id": "page-2"}], solo["versions"])
        self.assertEqual(original_destination["pages"][0], destination["pages"][0])
        self.assertEqual(original_destination["pages"][2], destination["pages"][2])

        experiment = world.latest("experiment", "experiment-1")
        self.assertEqual(("verified", 3, "ready", decision),
                         (experiment["state"], experiment["revision"], experiment["recovery_status"],
                          experiment["decision"]))
        self.assertEqual(decision, world.latest("decision", "decision-1"))

        release = world.latest("release", "release-1")
        self.assertEqual(("verified", 1, 1, 2, world.bodies["A"]["html_file"]),
                         (release["state"], release["revision"], release["expected_version"],
                          release["observed_version"], release["restore_ref"]))
        self.assertEqual({"page": "page-2", "component": None, "form": "form-1", "script": "ua-track-1",
                          "destination": "destination-1"}, release["before"])
        self.assertEqual(release["before"], release["after"])

        finish = world.latest("test_finish", "run-a:experiment-1")
        self.assertEqual(("verified", 3, True, "B1", 2, "B"),
                         (finish["body"]["state"], finish["revision"], finish["body"]["ledger_written"],
                          finish["body"]["next_idea"], finish["body"]["new_a_revision"], finish["body"]["keep"]))
        self.assertEqual([decision], world.ledger.lines)
        self.assertEqual([decision], world.ledger.added)
        self.assertEqual([("client-a", "opt_in", "cold", ())], world.ledger.next_requests)
        self.assertEqual(["https://www.example.com/solo"], world.page.calls)
        self.assertEqual(["convert_flow.split_step"], [call["action"] for call in world.skill06.calls])
        self.assertEqual([experiment], world.store.find("client-a", "experiment"))
        self.assertEqual([], world.store.jobs("client-a", "run-a"))
        evidence = json.loads(world.host.fetch_file("client-a", "run-a", answer["evidence"]).decode("utf-8"))
        self.assertTrue(evidence["verification"]["verified"])
        self.assertEqual({"traffic": True, "content": True, "form": True, "events": True},
                         evidence["verification"]["checks"])

    def test_winner_a_stays_as_version_a_and_the_loser_leaves_the_route(self):
        world = World(self)
        world.ready(verdict="keep_a", keep="A")
        original_a = world.store.get("client-a", "page_revision", "run-a:solo:A", revision=1)
        original_b = world.store.get("client-a", "page_revision", "run-a:solo:B", revision=1)
        answer = self.result(world.promote())
        self.assertEqual("done", answer["state"], answer)
        self.assertEqual({"revision": 1, "page_id": "page-1"}, answer["details"]["new_version_a"])
        self.assertEqual("A", answer["details"]["kept"])
        self.assertIsNone(world.store.get("client-a", "page_revision", "run-a:solo:A", revision=2),
                          "keeping A adds no copy of A")
        self.assertEqual(original_a, world.latest("page_revision", "run-a:solo:A"))
        self.assertEqual(original_b, world.store.get("client-a", "page_revision", "run-a:solo:B", revision=1))
        destination = world.latest("destination", "destination-1")
        solo = next(page for page in destination["pages"] if page["page_key"] == "solo")
        self.assertEqual([{"version": "A", "revision": 1, "page_id": "page-1"}], solo["versions"])
        release = world.latest("release", "release-1")
        self.assertEqual(("verified", 1, 1, world.bodies["B"]["html_file"]),
                         (release["state"], release["expected_version"], release["observed_version"],
                          release["restore_ref"]))
        self.assertEqual("page-1", release["before"]["page"])
        experiment = world.latest("experiment", "experiment-1")
        self.assertEqual(("verified", "keep_a"), (experiment["state"], experiment["decision"]["verdict"]))
        self.assertEqual([1], [len(world.ledger.lines)])
        self.assertEqual("keep_a", world.ledger.lines[0]["verdict"])
        self.assertEqual("B1", answer["details"]["next_idea"])

    def test_inconclusive_keeps_a_as_control(self):
        world = World(self)
        world.ready(verdict="inconclusive", keep="A")
        answer = self.result(world.promote())
        self.assertEqual("done", answer["state"], answer)
        self.assertEqual("A", answer["details"]["kept"])
        self.assertEqual({"revision": 1, "page_id": "page-1"}, answer["details"]["new_version_a"])
        experiment = world.latest("experiment", "experiment-1")
        self.assertEqual("inconclusive", experiment["decision"]["verdict"])
        self.assertIsNone(experiment["decision"]["number_verdict"]["winner"])
        self.assertEqual([world.decision], world.ledger.lines)
        self.assertEqual("B1", answer["details"]["next_idea"])
        solo = next(page for page in world.latest("destination", "destination-1")["pages"]
                    if page["page_key"] == "solo")
        self.assertEqual([{"version": "A", "revision": 1, "page_id": "page-1"}], solo["versions"])

    def test_the_keep_version_must_match_the_finished_decision(self):
        for verdict, keep, code in (("recommend_b", "A", "invalid_input"), ("keep_a", "B", "invalid_input"),
                                    ("inconclusive", "B", "invalid_input"), ("wait", "A", "conflict"),
                                    ("repair", "A", "conflict")):
            world = World(self)
            world.ready(verdict=verdict, keep=keep)
            before = world.raw_state()
            answer = self.result(world.promote())
            self.assertEqual(("refused", code), (answer["state"], answer["failure_code"]), (verdict, keep))
            self.assertEqual(before, world.raw_state(), (verdict, keep))
            self.assertEqual([], world.skill06.calls, (verdict, keep))
            self.assertEqual([], world.ledger.added, (verdict, keep))

    def test_a_missing_or_foreign_decision_is_refused(self):
        world = World(self)
        world.end()
        world.approve()
        world.serve("B")
        before = world.raw_state()
        missing = self.result(world.promote(decision_id="decision-1"))
        self.assertEqual(("refused", "missing_prerequisite"),
                         (missing["state"], missing["failure_code"]))
        self.assertEqual(before, world.raw_state())
        self.assertEqual([], world.skill06.calls)
        foreign = decision_record(world.experiment, "recommend_b", decision_id="decision-1", page_key="creators")
        world.store.put("decision", foreign)
        wrong = self.result(world.promote(decision_id="decision-1"))
        self.assertEqual(("refused", "invalid_input"), (wrong["state"], wrong["failure_code"]))
        self.assertIn("page_key", wrong["message"])
        self.assertEqual([], world.skill06.calls)
        self.assertEqual([], world.ledger.added)

    def test_exact_revisions_and_exact_release_ids_are_required(self):
        world = World(self)
        world.ready()
        before = world.raw_state()
        for change in ({"baseline_revision": 2}, {"challenger_revision": 2}):
            answer = self.result(world.promote(**change))
            self.assertEqual(("refused", "stale_revision", "after_fresh_diff"),
                             (answer["state"], answer["failure_code"], answer["retry"]), change)
            self.assertEqual(before, world.raw_state())
        self.assertEqual([], world.skill06.calls)

        reuse = World(self)
        reuse.ready()
        reuse.store.put("release", records.check("release", ex("release", release_id="release-1", state="verified")))
        before = reuse.raw_state()
        conflict = self.result(reuse.promote())
        self.assertEqual(("refused", "conflict"), (conflict["state"], conflict["failure_code"]))
        self.assertEqual(before, reuse.raw_state())
        self.assertEqual([], reuse.skill06.calls)

        once = World(self)
        once.ready()
        done = self.result(once.promote())
        self.assertEqual("release-1", done["details"]["release_id"])
        again = self.result(once.promote(release_id="release-2", command_id="command-3", request_key="request-3"))
        self.assertEqual(("refused", "conflict"), (again["state"], again["failure_code"]))
        self.assertEqual("release-1", once.latest("release", "release-1")["release_id"])
        self.assertIsNone(once.latest("release", "release-2"))

    def test_the_other_version_must_be_stored_and_put_backtable(self):
        world = World(self)
        Path(world.host.folder, world.bodies["B"]["html_file"]).unlink()
        world.ready(verdict="keep_a", keep="A")
        before = world.raw_state()
        missing = self.result(world.promote())
        self.assertEqual(("refused", "missing_prerequisite"), (missing["state"], missing["failure_code"]))
        self.assertIn("other version", missing["message"])
        self.assertEqual(before, world.raw_state())
        self.assertEqual([], world.skill06.calls)

        looked = World(self, page_body_changes={"B": {"needs_look": True}})
        looked.ready()
        before = looked.raw_state()
        look = self.result(looked.promote())
        self.assertEqual(("refused", "missing_prerequisite"), (look["state"], look["failure_code"]))
        self.assertIn("look", look["message"])
        self.assertEqual(before, looked.raw_state())
        self.assertEqual([], looked.skill06.calls)

        draft = World(self, solo_page_changes={"state": "draft"})
        draft.ready()
        before = draft.raw_state()
        unpublished = self.result(draft.promote())
        self.assertEqual(("refused", "missing_prerequisite"), (unpublished["state"], unpublished["failure_code"]))
        self.assertEqual(before, draft.raw_state())
        self.assertEqual([], draft.skill06.calls)

        same = World(self, page_ids={"B": "page-1"})
        same.ready()
        before = same.raw_state()
        duplicate = self.result(same.promote())
        self.assertEqual(("refused", "missing_prerequisite"), (duplicate["state"], duplicate["failure_code"]))
        self.assertEqual(before, same.raw_state())
        self.assertEqual([], same.skill06.calls)

    def test_recovery_must_be_available_unfrozen_and_unlocked(self):
        world = World(self)
        world.ready()
        stored_alert(world)
        before = world.raw_state()
        frozen = self.result(world.promote())
        self.assertEqual(("refused", "conflict", "after_reconcile"),
                         (frozen["state"], frozen["failure_code"], frozen["retry"]))
        self.assertEqual(before, world.raw_state())
        self.assertEqual([], world.skill06.calls)

        locked = World(self)
        locked.ready()
        stored_lock(locked)
        before = locked.raw_state()
        shut = self.result(locked.promote())
        self.assertEqual(("refused", "conflict", "after_reconcile"),
                         (shut["state"], shut["failure_code"], shut["retry"]))
        self.assertEqual(before, locked.raw_state())
        self.assertEqual([], locked.skill06.calls)

        bare = World(self)
        bare.ready()
        bare.finish.recovery = None
        before = bare.raw_state()
        unavailable = self.result(bare.promote())
        self.assertEqual(("refused", "unavailable"), (unavailable["state"], unavailable["failure_code"]))
        self.assertEqual(before, bare.raw_state())
        self.assertEqual([], bare.skill06.calls)

        no_ledger = World(self)
        no_ledger.ready()
        no_ledger.finish.learning_ledger = None
        before = no_ledger.raw_state()
        missing_ledger = self.result(no_ledger.promote())
        self.assertEqual(("refused", "unavailable"),
                         (missing_ledger["state"], missing_ledger["failure_code"]))
        self.assertEqual(before, no_ledger.raw_state())
        self.assertEqual([], no_ledger.skill06.calls)

    def test_f46_can_put_the_other_version_back_after_promotion(self):
        world = World(self)
        world.ready()
        done = self.result(world.promote())
        self.assertEqual("done", done["state"], done)
        world.approve(approval_id="approval-2", action="page.restore", kind="publish",
                      object_ref={"kind": "page", "id": "run-a:solo:A", "revision": 1})
        world.serve("A")
        command = records.check("command", ex(
            "command", command_id="command-9", request_key="request-9", action="page.restore",
            target={"kind": "release", "id": "release-1"}, expected_revision=0,
            inputs={"page_key": "solo", "version": "A", "revision": 1, "release_id": "release-1"},
            approval_refs=["approval-2"]))
        restored = self.result(world.recovery.handle(command))
        self.assertEqual("done", restored["state"], restored)
        self.assertTrue(restored["details"]["verified"])
        self.assertEqual(("restored", 3),
                         (world.latest("release", "release-1")["state"],
                          world.latest("release", "release-1")["revision"]))
        actions = [call["action"] for call in world.skill06.calls]
        self.assertIn("page.put_back", actions)
        self.assertIn("page.publish", actions)

class TestLedgerOnceAndNextIdea(Base):
    def test_result_is_written_once_and_a_repeat_changes_nothing(self):
        world = World(self)
        world.ready()
        first = self.result(world.promote())
        self.assertEqual("done", first["state"], first)
        self.assertEqual([world.decision], world.ledger.lines)
        self.assertEqual(1, len(world.ledger.added))
        self.assertEqual([("client-a", "opt_in", "cold", ())], world.ledger.next_requests)
        self.assertEqual("B1", first["details"]["next_idea"])
        page_calls, split_calls = len(world.page.calls), len(world.skill_split_calls())
        destination = world.latest("destination", "destination-1")
        finish = world.latest("test_finish", "run-a:experiment-1")
        again = self.result(world.promote(command_id="command-3", request_key="request-3"))
        self.assertEqual("done", again["state"], again)
        self.assertIn("already finished", again["message"])
        self.assertEqual(first["details"], again["details"])
        self.assertEqual(page_calls, len(world.page.calls))
        self.assertEqual(split_calls, len(world.skill_split_calls()))
        self.assertEqual(1, len(world.ledger.lines))
        self.assertEqual(1, len(world.ledger.added))
        self.assertEqual(destination, world.latest("destination", "destination-1"))
        self.assertEqual(finish, world.latest("test_finish", "run-a:experiment-1"))
        self.assertEqual([("client-a", "opt_in", "cold", ())], world.ledger.next_requests)

    def test_the_next_idea_offered_is_the_one_the_ledger_picks(self):
        ledger = RecordingLedger(next_idea_answer="B6")
        world = World(self, ledger=ledger)
        world.ready()
        answer = self.result(world.promote())
        self.assertEqual("done", answer["state"], answer)
        self.assertEqual("B6", answer["details"]["next_idea"])
        self.assertEqual({"idea": "B6", "started": False, "requires_owner_yes": True},
                         answer["details"]["next_test"])
        self.assertEqual([("client-a", "opt_in", "cold", ())], ledger.next_requests)
        self.assertEqual([world.decision], ledger.added)
        empty_ledger = RecordingLedger(next_idea_answer=None)
        empty = World(self, ledger=empty_ledger)
        empty.ready()
        none_left = self.result(empty.promote())
        self.assertEqual("done", none_left["state"], none_left)
        self.assertIsNone(none_left["details"]["next_idea"])
        self.assertEqual({"idea": None, "started": False, "requires_owner_yes": True},
                         none_left["details"]["next_test"])
        self.assertIn("no untested idea", none_left["message"])
        self.assertEqual(1, len(empty_ledger.added))

    def test_a_ledger_failure_is_not_done_and_a_retry_writes_the_result_once(self):
        ledger = RecordingLedger(fail_add=True)
        world = World(self, ledger=ledger)
        world.ready()
        failed = self.result(world.promote())
        self.assertEqual(("failed", "unavailable", "after_reconcile"),
                         (failed["state"], failed["failure_code"], failed["retry"]))
        self.assertIn("learning ledger", failed["message"])
        self.assertEqual(1, len(world.skill_split_calls()))
        self.assertEqual(0, len(ledger.added))
        finish = world.latest("test_finish", "run-a:experiment-1")
        self.assertEqual(("verified", False, 2), (finish["body"]["state"], finish["body"]["ledger_written"], finish["revision"]))
        self.assertEqual("verified", world.latest("experiment", "experiment-1")["state"])
        self.assertEqual(2, world.latest("page_revision", "run-a:solo:A")["revision"])
        ledger.fail_add = False
        resumed = self.result(world.promote(command_id="command-3", request_key="request-3", approved=False))
        self.assertEqual("done", resumed["state"], resumed)
        self.assertEqual(1, len(ledger.lines))
        self.assertEqual(1, len(ledger.added))
        self.assertEqual("B1", resumed["details"]["next_idea"])
        self.assertEqual(1, len(world.skill_split_calls()))
        finish = world.latest("test_finish", "run-a:experiment-1")
        self.assertEqual(("verified", True, 3), (finish["body"]["state"], finish["body"]["ledger_written"], finish["revision"]))

    def test_a_decision_already_in_the_ledger_is_not_added_again(self):
        ledger = RecordingLedger(fail_add=True)
        world = World(self, ledger=ledger)
        world.ready()
        self.assertEqual("failed", self.result(world.promote())["state"])
        ledger.fail_add = False
        ledger.lines.append(copy.deepcopy(world.decision))  # the line was written before the record moved on
        resumed = self.result(world.promote(command_id="command-3", request_key="request-3"))
        self.assertEqual("done", resumed["state"], resumed)
        self.assertEqual(1, len(ledger.lines))
        self.assertEqual(0, len(ledger.added), "the readable ledger line prevented a second write")


class TestClientsAndNoNewTest(Base):
    def test_two_clients_use_their_own_ledger_and_records(self):
        ledger = RecordingLedger()
        world = World(self, ledger=ledger)
        world.add_client("client-b")
        world.ready()
        first = self.result(world.promote())
        self.assertEqual("done", first["state"], first)
        self.assertEqual("B1", first["details"]["next_idea"])
        self.assertEqual("B0", ledger.next_idea("client-b", "opt_in", "cold"),
                         "client-a's result does not reach client-b's ledger")
        client_a_before = {
            "experiment": world.latest("experiment", "experiment-1", "client-a"),
            "destination": world.latest("destination", "destination-1", "client-a"),
            "release": world.latest("release", "release-1", "client-a"),
            "pages": [world.store.get("client-a", "page_revision", "run-a:solo:A"),
                      world.store.get("client-a", "page_revision", "run-a:solo:B")],
            "finish": world.latest("test_finish", "run-a:experiment-1", "client-a"),
        }
        ended = self.result(world.finish.handle(world.command(
            "finish.end", world.end_inputs(), client_id="client-b",
            command_id="command-b1", request_key="request-b1")))
        self.assertEqual("done", ended["state"], ended)
        world.approve(client_id="client-b", approval_id="approval-1")
        world.serve("B")
        second = self.result(world.finish.handle(world.command(
            "finish.promote", world.promote_inputs(keep="B", decision_id="decision-1"),
            approval_refs=["approval-1"], client_id="client-b",
            command_id="command-b2", request_key="request-b2")))
        self.assertEqual("done", second["state"], second)
        self.assertEqual("B1", second["details"]["next_idea"])
        self.assertEqual(2, len(ledger.lines))
        self.assertEqual({"client-a", "client-b"}, {line["client_id"] for line in ledger.lines})
        self.assertEqual([decision["client_id"] for decision in ledger.added], ["client-a", "client-b"])
        self.assertEqual("B1", ledger.next_idea("client-a", "opt_in", "cold"))
        self.assertEqual("B1", ledger.next_idea("client-b", "opt_in", "cold"))
        client_a_after = {
            "experiment": world.latest("experiment", "experiment-1", "client-a"),
            "destination": world.latest("destination", "destination-1", "client-a"),
            "release": world.latest("release", "release-1", "client-a"),
            "pages": [world.store.get("client-a", "page_revision", "run-a:solo:A"),
                      world.store.get("client-a", "page_revision", "run-a:solo:B")],
            "finish": world.latest("test_finish", "run-a:experiment-1", "client-a"),
        }
        self.assertEqual(client_a_before, client_a_after, "client-b's finish never changes client-a")
        b_destination = world.latest("destination", "destination-1", "client-b")
        b_solo = next(page for page in b_destination["pages"] if page["page_key"] == "solo")
        self.assertEqual([{"version": "A", "revision": 2, "page_id": "page-2"}], b_solo["versions"])
        self.assertEqual("client-b", world.latest("release", "release-1", "client-b")["client_id"])

    def test_one_client_cannot_read_another_clients_decision(self):
        world = World(self)
        world.give_decision("recommend_b", "decision-a-only")
        world.add_client("client-b", decision_id="decision-1")
        ended = self.result(world.finish.handle(world.command(
            "finish.end", world.end_inputs(), client_id="client-b",
            command_id="command-b1", request_key="request-b1")))
        self.assertEqual("done", ended["state"], ended)
        world.approve(client_id="client-b", approval_id="approval-1")
        world.serve("B")
        answer = self.result(world.finish.handle(world.command(
            "finish.promote", world.promote_inputs(keep="B", decision_id="decision-a-only"),
            approval_refs=["approval-1"], client_id="client-b",
            command_id="command-b2", request_key="request-b2")))
        self.assertEqual(("refused", "missing_prerequisite"), (answer["state"], answer["failure_code"]))
        self.assertEqual([], world.skill06.calls)
        self.assertEqual([], world.ledger.added)
        self.assertEqual("decision-a-only", world.latest("decision", "decision-a-only", "client-a")["decision_id"])
        self.assertIsNone(world.latest("decision", "decision-a-only", "client-b"))

    def test_no_new_test_starts_without_the_owner_yes(self):
        world = World(self)
        world.ready()
        decisions_before = world.store.find("client-a", "decision")
        done = self.result(world.promote())
        self.assertEqual("done", done["state"], done)
        self.assertEqual({"idea": "B1", "started": False, "requires_owner_yes": True},
                         done["details"]["next_test"])
        self.assertEqual([world.latest("experiment", "experiment-1")], world.store.find("client-a", "experiment"))
        self.assertEqual(decisions_before, world.store.find("client-a", "decision"))
        self.assertEqual([], world.store.jobs("client-a", "run-a"))
        self.assertEqual(["convert_flow.split_step"], [call["action"] for call in world.skill06.calls])
        self.assertEqual(1, world.latest("split_run", "run-a:experiment-1")["revision"])
        self.assertEqual([("client-a", "approval-1")], list(world.approvals._approvals))
        fresh = World(self)
        fresh.ready()
        raw = fresh.raw_state()
        with self.assertRaises(records.ContractError):
            fresh.promote(start_next=True)
        self.assertEqual(raw, fresh.raw_state())
        self.assertEqual([], fresh.skill06.calls)

    def test_operator_confirmed_by_hand_path_verifies_then_promotes(self):
        world = World(self)
        world.ready()
        world.skill06.behavior = "by_hand"
        first = self.result(world.promote())
        self.assertEqual("waiting_on_owner", first["state"], first)
        self.assertEqual(PATH_OPERATOR_REQUIRED, first["details"]["path"])
        self.assertEqual(1, len(world.skill_split_calls()))
        self.assertEqual("operator_required",
                         world.latest("test_finish", "run-a:experiment-1")["body"]["state"])
        world.serve("B")
        done = self.result(world.promote(operator_confirmed=True, command_id="command-3", request_key="request-3"))
        self.assertEqual("done", done["state"], done)
        self.assertEqual(PATH_PROMOTE, done["details"]["path"])
        self.assertTrue(done["details"]["operator_confirmed"])
        self.assertTrue(done["details"]["by_hand_verified"])
        self.assertEqual(1, len(world.skill_split_calls()), "the confirmed by-hand path never resends split_finish")
        self.assertEqual(1, len(world.ledger.added))
        self.assertEqual("B1", done["details"]["next_idea"])
        self.assertEqual("verified", world.latest("experiment", "experiment-1")["state"])
        evidence = json.loads(world.host.fetch_file("client-a", "run-a", done["evidence"]).decode("utf-8"))
        self.assertTrue(evidence["operator_confirmed"])
        self.assertTrue(evidence["verification"]["verified"])

    def test_a_kept_page_behind_a_bot_check_waits_for_the_owners_own_word(self):
        """Skill 6 ended the split, or the owner did by hand; either way nothing is promoted, and nothing given up, before the owner has looked."""
        says = ("The split test on solo is ended. I opened https://www.example.com/solo in a private browser window and saw version B of solo there, "
                "the same as its preview.")
        for behavior, more in (("done", {}), ("by_hand", {"operator_confirmed": True})):
            with self.subTest(behavior):
                world = World(self, skill06_behavior=behavior)
                world.ready()
                world.page.ok, world.page.status, world.page.bot_check = False, 403, True
                if more:
                    self.assertEqual("waiting_on_owner", world.promote()["state"])
                asked = self.result(world.promote(command_id="command-3", request_key="request-3", **more))
                self.assertEqual(("refused", "unavailable", "after_owner"), (asked["state"], asked["failure_code"], asked["retry"]), asked)
                self.assertEqual(says, asked["details"]["plan"])
                self.assertIn("action split.finish", asked["recovery_action"])
                self.assertIn("Then send finish.promote with that yes.", asked["recovery_action"])
                self.assertNotEqual("unresolved", world.latest("experiment", "experiment-1")["state"])
                self.assertEqual(([], []), (world.ledger.added, list(world.host.messages)))

                world.approve(plan=says)
                world.skill06.held = False
                self.assertEqual("conflict", world.promote(command_id="command-4", request_key="request-4", **more)["failure_code"], "the account does not hold it")
                world.skill06.held, world.page.bot_check = True, False
                self.assertNotEqual("done", world.promote(command_id="command-5", request_key="request-5", **more)["state"], "a plain 403 is no bot check")
                if more:  # that plain 403 left the test unresolved, as it always did: the owner's yes is asked for its new revision
                    world.approve(plan=says)
                world.page.bot_check = True
                done = self.result(world.promote(command_id="command-6", request_key="request-6", **more))
                self.assertEqual("done", done["state"], done)
                self.assertIsNone(done["details"]["read_back_at"])
                self.assertTrue(done["details"]["seen_by_owner_at"])
                self.assertIn("the owner saw the page", done["message"])
                self.assertNotIn("read back correctly", done["message"])
                self.assertEqual(1, len(world.skill_split_calls()), "the split is ended once")
                kept = world.latest("test_finish", "run-a:experiment-1")["body"]
                self.assertEqual((None, done["details"]["seen_by_owner_at"]), (kept["read_back_at"], kept["seen_by_owner_at"]))

    def test_operator_confirmed_without_the_live_result_promotes_nothing(self):
        world = World(self)
        world.ready()
        world.skill06.behavior = "by_hand"
        self.assertEqual("waiting_on_owner", world.promote()["state"])
        world.serve("A")
        failed = self.result(world.promote(operator_confirmed=True, command_id="command-3", request_key="request-3"))
        self.assertEqual(("failed", "check_failed", "after_reconcile"),
                         (failed["state"], failed["failure_code"], failed["retry"]))
        self.assertEqual("unresolved", world.latest("experiment", "experiment-1")["state"])
        self.assertEqual("unknown", world.latest("release", "release-1")["state"])
        self.assertEqual("failed", world.latest("test_finish", "run-a:experiment-1")["body"]["state"])
        self.assertIsNone(world.store.get("client-a", "page_revision", "run-a:solo:A", revision=2))
        self.assertEqual([], world.ledger.added)
        self.assertEqual(1, len(world.skill_split_calls()))
        self.assertEqual(1, len(world.host.messages))

    def test_verification_failure_never_declares_the_winner_promoted(self):
        cases = [
            ("wrong_code", lambda w: setattr(w.page, "served", w.served("A"))),
            ("missing_form", lambda w: setattr(w.page, "served", f"<html>{CODE['B']}<script>ua-track-1</script></html>")),
            ("missing_script", lambda w: setattr(w.page, "served", f"<html>{CODE['B']}<form id='form-1'></form></html>")),
            ("http_500", lambda w: (setattr(w.page, "ok", False), setattr(w.page, "status", 500))),
        ]
        for label, break_page in cases:
            world = World(self)
            world.ready()
            break_page(world)
            before_destination = world.latest("destination", "destination-1")
            answer = self.result(world.promote())
            self.assertEqual(("failed", "check_failed", "after_reconcile"),
                             (answer["state"], answer["failure_code"], answer["retry"]), label)
            self.assertEqual("unresolved", answer["details"]["state"], label)
            self.assertTrue(answer["details"]["problems"], label)
            self.assertEqual("unresolved", world.latest("experiment", "experiment-1")["state"], label)
            self.assertEqual("unresolved", world.latest("experiment", "experiment-1")["recovery_status"], label)
            self.assertEqual("unknown", world.latest("release", "release-1")["state"], label)
            self.assertEqual("failed", world.latest("test_finish", "run-a:experiment-1")["body"]["state"], label)
            self.assertIsNone(world.store.get("client-a", "page_revision", "run-a:solo:A", revision=2), label)
            self.assertEqual(before_destination, world.latest("destination", "destination-1"), label)
            self.assertEqual([], world.ledger.added, label)
            self.assertEqual(1, len(world.skill_split_calls()), label)
            self.assertEqual(1, len(world.host.messages), label)
            evidence = json.loads(world.host.fetch_file("client-a", "run-a", answer["evidence"]).decode("utf-8"))
            self.assertTrue(evidence["problems"], label)
            retry = self.result(world.promote(command_id="command-3", request_key="request-3"))
            self.assertEqual(("refused", "conflict", "after_reconcile"),
                             (retry["state"], retry["failure_code"], retry["retry"]), label)
            self.assertEqual(1, len(world.skill_split_calls()), label)

    def test_readback_uses_the_fetch_it_was_given(self):
        world = World(self)
        world.finish = Finish(
            world.store, world.host, world.now, authority=world.authority, history=world.history,
            skill06=world.skill06, recovery=world.recovery, learning_ledger=world.ledger, fetch=world.page)
        world.ready()
        with mock.patch("urllib.request.urlopen", side_effect=AssertionError("opened the web itself")) as urlopen:
            answer = self.result(world.promote())
        urlopen.assert_not_called()  # the plain read turns any exception into a reading, so ask the patch
        self.assertEqual("done", answer["state"], answer)
        self.assertEqual(["https://www.example.com/solo"], world.page.calls)
        self.assertIs(finish_module._http_get, Finish(world.store, world.host).http_get, "the default is unchanged")

    def test_a_refused_split_or_unconfirmed_kept_page_never_promotes(self):
        world = World(self)
        world.ready()
        world.skill06.behavior = "refuses"
        refused = self.result(world.promote())
        self.assertEqual(("failed", "provider_refused", "after_reconcile"),
                         (refused["state"], refused["failure_code"], refused["retry"]))
        self.assertEqual("failed", world.latest("test_finish", "run-a:experiment-1")["body"]["state"])
        self.assertEqual("closed_to_analysis", world.latest("experiment", "experiment-1")["state"])
        self.assertIsNone(world.latest("release", "release-1"))
        self.assertEqual([], world.ledger.added)
        self.assertEqual(1, len(world.skill_split_calls()))
        world.skill06.behavior = "done"
        retried = self.result(world.promote(command_id="command-3", request_key="request-3"))
        self.assertEqual("done", retried["state"], retried)
        self.assertEqual(2, len(world.skill_split_calls()))
        self.assertEqual(1, len(world.ledger.added))
        for behavior in ("done_no_kept", "done_no_objects"):
            fresh = World(self)
            fresh.ready()
            fresh.skill06.behavior = behavior
            failed = self.result(fresh.promote())
            self.assertEqual(("failed", "check_failed", "after_reconcile"),
                             (failed["state"], failed["failure_code"], failed["retry"]), behavior)
            self.assertEqual("unresolved", fresh.latest("experiment", "experiment-1")["state"], behavior)
            self.assertEqual("unknown", fresh.latest("release", "release-1")["state"], behavior)
            self.assertIsNone(fresh.store.get("client-a", "page_revision", "run-a:solo:A", revision=2), behavior)
            self.assertEqual([], fresh.ledger.added, behavior)
            self.assertEqual(1, len(fresh.host.messages), behavior)


class TestWiringAndSupportedSurface(Base):
    def test_actions_register_with_the_dispatcher_and_never_edit_actions_json(self):
        world = World(self)
        dispatcher = stand_ins.DispatcherStandIn(world.store, now=world.now)
        world.finish.register_with(dispatcher)
        self.assertEqual({ACTION_END, ACTION_PROMOTE, ACTION_OPERATOR}, set(INPUT_SCHEMAS))
        for action, schema in INPUT_SCHEMAS.items():
            self.assertIn(action, dispatcher.handlers)
            self.assertIsInstance(validate.problems({}, schema, "actions.json"), list)
        self.assertNotIn(ACTION_END, tables.actions())
        self.assertNotIn(ACTION_PROMOTE, tables.actions())
        self.assertNotIn(ACTION_OPERATOR, tables.actions())
        end_command = world.command("finish.end", world.end_inputs(), expected_revision=1,
                                    command_id="command-1", request_key="request-1")
        ended = self.result(dispatcher.submit(end_command))
        self.assertEqual(("done", PATH_END), (ended["state"], ended["details"]["path"]))
        again = self.result(dispatcher.submit(world.command(
            "finish.end", world.end_inputs(), expected_revision=1,
            command_id="command-11", request_key="request-1")))
        self.assertEqual(ended, again)
        self.assertEqual(2, world.latest("experiment", "experiment-1")["revision"])
        world.approve()
        world.give_decision("recommend_b")
        world.serve("B")
        promote_command = world.command(
            "finish.promote", world.promote_inputs(), approval_refs=["approval-1"],
            expected_revision=2, command_id="command-2", request_key="request-2")
        promoted = self.result(dispatcher.submit(promote_command))
        self.assertEqual("done", promoted["state"], promoted)
        self.assertEqual(promoted, world.store.result_of("client-a", "request-2"))
        broken = world.command(
            "finish.promote", world.promote_inputs(control_traffic=99), approval_refs=["approval-1"],
            expected_revision=2, command_id="command-3", request_key="request-3")
        with self.assertRaises(records.ContractError) as caught:
            dispatcher.submit(broken)
        self.assertEqual(["inputs.control_traffic"], [problem.where for problem in caught.exception.problems])
        self.assertIsNone(world.store.result_of("client-a", "request-3"))
        self.assertEqual("verified", world.latest("experiment", "experiment-1")["state"])

    def test_the_typed_paths_and_module_surface(self):
        self.assertEqual("finish", Finish.module)
        self.assertEqual(("end", "promote", "operator_required"), PATHS)
        self.assertEqual((ACTION_END, ACTION_PROMOTE, ACTION_OPERATOR), ACTIONS)
        source = Path(finish_module.__file__).read_text(encoding="utf-8")
        for banned in ("playwright", "selenium", "queryselector", "puppeteer"):
            self.assertNotIn(banned, source.lower())
        self.assertIn("funnels.split_finish", source)
        world = World(self)
        self.assertEqual([], contract_tests.missing_parts(world.finish, interfaces.Module))
        answer = self.result(world.finish.handle(ex("command")))
        self.assertEqual(("refused", "unsupported"), (answer["state"], answer["failure_code"]))
        self.assertEqual([], world.skill06.calls)


if __name__ == "__main__":
    unittest.main()

