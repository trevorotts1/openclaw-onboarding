"""F43-A2 and F43-A3: one splitter, one stable assignment per unit, no reassignment after a retry."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ENGINE = HERE.parents[1]
for entry in (str(ENGINE), str(HERE)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

import support  # noqa: E402
from ufa.core.contracts import records, stand_ins  # noqa: E402
from ufa.core.contracts.interfaces import Refusal  # noqa: E402
from ufa.experiments.assignment.assignment import (FollowUpAssignment, METHODS, arm_for,  # noqa: E402
                                                   follow_up_splitter)


def experiment(**changes):
    return support.example("experiment", **changes)


def fresh(**changes):
    clock = stand_ins.Clock()
    outcomes = stand_ins.OutcomesStandIn()
    return FollowUpAssignment(outcomes, now=clock), outcomes, clock, experiment(**changes)


class TestStableAssignment(unittest.TestCase):
    def test_one_unit_is_assigned_once_and_a_retry_never_moves_it(self):
        flow, outcomes, clock, exp = fresh()
        first = flow.assign(exp, "contact-1")
        self.assertTrue(first["created"])
        self.assertIn(first["arm"], ("A", "B"))
        line = records.check("assignment_outcome", first["assignment"])
        self.assertEqual(("assignment", "experiment-1", "contact-1", first["arm"], "solo", "ufa_assignment", "live"),
                         (line["record_type"], line["experiment_id"], line["unit_id"], line["arm"], line["page_key"],
                          line["event_source"], line["environment"]))
        self.assertEqual(records.time_text(clock()), line["assigned_at"])
        self.assertEqual("unknown", line["consent"])
        self.assertEqual([line], outcomes.lines("client-a", "location-a", "run-a"))
        clock.forward(120)
        for attempt in range(4):
            again = flow.assign(exp, "contact-1", consent="granted", environment="test")
            self.assertFalse(again["created"], attempt)
            self.assertEqual(first["arm"], again["arm"])
            self.assertEqual(line["record_id"], again["assignment"]["record_id"])
            self.assertEqual(line, again["assignment"])
        self.assertEqual(1, len(outcomes.lines("client-a", "location-a", "run-a")),
                         "a retry writes no second assignment line")

    def test_a_ledger_retry_with_the_other_arm_cannot_reassign_a_past_assignment(self):
        flow, outcomes, clock, exp = fresh()
        line = flow.assign(exp, "contact-1")["assignment"]
        other = "B" if line["arm"] == "A" else "A"
        tampered = dict(line, record_id="asg-tampered", arm=other)
        self.assertFalse(outcomes.record(tampered), "F36's ledger refuses a second assignment of the same unit")
        self.assertEqual(1, outcomes.counts("client-a", "location-a", "run-a", experiment_id="experiment-1", arm=line["arm"])["assigned"])
        self.assertIsNone(outcomes.counts("client-a", "location-a", "run-a", experiment_id="experiment-1", arm=other))
        self.assertEqual(line["arm"], flow.assignment_of(exp, "contact-1")["arm"])

    def test_exposure_is_recorded_once_and_retries_never_reassign_the_arm(self):
        flow, outcomes, clock, exp = fresh()
        first = flow.assign(exp, "contact-1")
        exposure = flow.expose(first["assignment"])
        self.assertTrue(exposure["created"])
        self.assertEqual(first["arm"], exposure["arm"])
        record = records.check("assignment_outcome", exposure["exposure"])
        self.assertEqual(("exposure", first["arm"], "contact-1", "experiment-1"),
                         (record["record_type"], record["arm"], record["unit_id"], record["experiment_id"]))
        clock.forward(60)
        again = flow.expose(first["assignment"])
        self.assertFalse(again["created"])
        self.assertEqual(exposure["exposure"], again["exposure"])
        retry = flow.assign(exp, "contact-1")
        self.assertFalse(retry["created"])
        self.assertEqual(first["arm"], retry["arm"])
        exposure_lines = [line for line in outcomes.lines("client-a", "location-a", "run-a") if line["record_type"] == "exposure"]
        assignment_lines = [line for line in outcomes.lines("client-a", "location-a", "run-a") if line["record_type"] == "assignment"]
        self.assertEqual((1, 1), (len(exposure_lines), len(assignment_lines)))
        # an exposure built from a tampered assignment line with the other arm is refused and writes nothing
        other = "B" if first["arm"] == "A" else "A"
        with self.assertRaises(Refusal):
            flow.expose(dict(first["assignment"], record_id="asg-other", arm=other))
        self.assertEqual(1, len([line for line in outcomes.lines("client-a", "location-a", "run-a") if line["record_type"] == "exposure"]))

    def test_a_closed_test_refuses_new_units_but_returns_the_past_assignment_on_a_retry(self):
        flow, outcomes, clock, exp = fresh()
        first = flow.assign(exp, "contact-1")
        for state in ("closed_to_analysis", "awaiting_decision", "verified", "restored", "unresolved"):
            closed = dict(exp, state=state)
            with self.subTest(state=state):
                with self.assertRaises(Refusal):
                    flow.assign(closed, f"new-{state}")
                retry = flow.assign(closed, "contact-1")
                self.assertFalse(retry["created"])
                self.assertEqual(first["arm"], retry["arm"])
                self.assertEqual(first["assignment"], retry["assignment"])

    def test_assignment_is_even_deterministic_and_counted_once_per_unit(self):
        flow, outcomes, clock, exp = fresh()
        units = [f"contact-{number}" for number in range(200)]
        arms = []
        for unit in units:
            result = flow.assign(exp, unit)
            self.assertTrue(result["created"])
            self.assertEqual(arm_for(exp, unit), result["arm"])
            arms.append(result["arm"])
        self.assertEqual({"A", "B"}, set(arms))
        self.assertTrue(70 <= arms.count("A") <= 130, arms.count("A"))
        self.assertEqual(arms, [arm_for(exp, unit) for unit in units], "the same unit always gets the same arm")
        for unit in units:
            self.assertFalse(flow.assign(exp, unit)["created"])
        self.assertEqual(200, outcomes.counts("client-a", "location-a", "run-a", experiment_id="experiment-1")["assigned"])
        count_a = outcomes.counts("client-a", "location-a", "run-a", experiment_id="experiment-1", arm="A")["assigned"]
        count_b = outcomes.counts("client-a", "location-a", "run-a", experiment_id="experiment-1", arm="B")["assigned"]
        self.assertEqual((arms.count("A"), arms.count("B"), 200), (count_a, count_b, count_a + count_b))

    def test_two_clients_with_one_unit_name_never_share_an_assignment(self):
        flow, outcomes, clock, exp = fresh()
        mine = flow.assign(exp, "contact-1")
        other_exp = experiment(client_id="client-b", workspace_id="workspace-b", location_id="location-b")
        theirs = flow.assign(other_exp, "contact-1")
        self.assertTrue(theirs["created"])
        self.assertNotEqual(mine["assignment"]["record_id"], theirs["assignment"]["record_id"])
        self.assertEqual(1, len(outcomes.lines("client-a", "location-a", "run-a")))
        self.assertEqual(1, len(outcomes.lines("client-b", "location-b", "run-a")))
        self.assertEqual(mine["arm"], flow.assign(exp, "contact-1")["arm"])
        self.assertEqual(theirs["arm"], flow.assign(other_exp, "contact-1")["arm"])

    def test_a_blank_or_malformed_unit_is_refused(self):
        flow, outcomes, clock, exp = fresh()
        for bad in ("", None, "has space", "a" * 129, "ünicode"):
            with self.subTest(unit=bad), self.assertRaises(Refusal):
                flow.assign(exp, bad)
        self.assertIsNone(outcomes.lines("client-a", "location-a", "run-a"))


class TestOneSplitter(unittest.TestCase):
    """For native follow-up use a verified workflow split or one persisted contact assignment; suppress second splitters."""

    def test_without_a_verified_workflow_split_one_persisted_assignment_is_used(self):
        plan = follow_up_splitter(workflow_split_verified=False)
        self.assertEqual("persisted_contact_assignment", plan["method"])
        self.assertFalse(plan["second_splitter_suppressed"])
        self.assertTrue(plan["reason"])
        flow, outcomes, clock, exp = fresh()
        result = flow.assign_for(exp, "contact-1", workflow_split_verified=False)
        self.assertEqual("persisted_contact_assignment", result["plan"]["method"])
        self.assertTrue(result["created"])
        self.assertIn(result["arm"], ("A", "B"))

    def test_a_verified_workflow_split_is_used_and_no_persisted_assignment_is_made(self):
        plan = follow_up_splitter(workflow_split_verified=True)
        self.assertEqual("workflow_split", plan["method"])
        self.assertFalse(plan["second_splitter_suppressed"])
        flow, outcomes, clock, exp = fresh()
        result = flow.assign_for(exp, "contact-1", workflow_split_verified=True)
        self.assertEqual("workflow_split", result["plan"]["method"])
        self.assertIsNone(result["assignment"])
        self.assertIsNone(result["arm"])
        self.assertFalse(result["created"])
        self.assertIsNone(flow.assignment_of(exp, "contact-1"))
        self.assertIsNone(outcomes.lines("client-a", "location-a", "run-a"))

    def test_a_second_splitter_is_suppressed_and_a_recorded_method_stays(self):
        for existing in METHODS:
            with self.subTest(existing=existing):
                plan = follow_up_splitter(existing=existing, workflow_split_verified=(existing != "workflow_split"))
                self.assertEqual(existing, plan["method"])
                self.assertTrue(plan["second_splitter_suppressed"])
                self.assertIn("suppressed", plan["reason"])
        flow, outcomes, clock, exp = fresh()
        persisted = flow.assign_for(exp, "contact-1", workflow_split_verified=False)
        self.assertTrue(persisted["created"])
        # the recorded persisted method stays when a workflow split is proven later; the second splitter is suppressed
        kept = flow.assign_for(exp, "contact-2", workflow_split_verified=True,
                               existing_method="persisted_contact_assignment")
        self.assertTrue(kept["plan"]["second_splitter_suppressed"])
        self.assertEqual("persisted_contact_assignment", kept["plan"]["method"])
        self.assertTrue(kept["created"], "the one persisted splitter still assigns the contact")
        self.assertIn(kept["arm"], ("A", "B"))
        # when the workflow split is the recorded method, no persisted assignment is made for a second splitter
        workflow_flow, workflow_outcomes, _, workflow_exp = fresh()
        blocked = workflow_flow.assign_for(workflow_exp, "contact-1", workflow_split_verified=True,
                                           existing_method="workflow_split")
        self.assertTrue(blocked["plan"]["second_splitter_suppressed"])
        self.assertEqual("workflow_split", blocked["plan"]["method"])
        self.assertIsNone(blocked["assignment"], "a second splitter writes no assignment")
        self.assertIsNone(workflow_flow.assignment_of(workflow_exp, "contact-1"))
        self.assertIsNone(workflow_outcomes.lines("client-a", "location-a", "run-a"))
        self.assertEqual(2, len(outcomes.lines("client-a", "location-a", "run-a")))

    def test_an_unknown_method_is_refused(self):
        with self.assertRaises(Refusal):
            follow_up_splitter(existing="random_coin")


class TestNoDifferentReviewerExperience(unittest.TestCase):
    """F43-A2: no reviewer, owner or preview unit is treated differently from any other unit."""

    def test_reviewer_like_units_follow_the_same_rule_and_are_never_skipped(self):
        flow, outcomes, clock, exp = fresh()
        units = ("reviewer-1", "meta-reviewer", "preview-bot", "owner-1", "contact-9", "visitor-1")
        for unit in units:
            first = flow.assign(exp, unit)
            self.assertTrue(first["created"], f"{unit} must not be skipped or excluded")
            self.assertIn(first["arm"], ("A", "B"))
            self.assertEqual(arm_for(exp, unit), first["arm"], f"{unit} follows the same rule")
            retry = flow.assign(exp, unit)
            self.assertFalse(retry["created"])
            self.assertEqual(first["arm"], retry["arm"])
        self.assertEqual(len(units), len(outcomes.lines("client-a", "location-a", "run-a")))

    def test_splitter_choice_does_not_depend_on_any_person(self):
        result = follow_up_splitter(workflow_split_verified=False)
        self.assertEqual({"method", "second_splitter_suppressed", "reason"}, set(result))
        self.assertNotIn("reviewer", result["reason"].lower())


if __name__ == "__main__":
    unittest.main()
