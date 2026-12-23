"""F43-A6 and F43-A7: visits and sign-ups come only from Convert & Flow, or are not counted; never zero."""
from __future__ import annotations

import re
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
from ufa.experiments.assignment import numbers  # noqa: E402
from ufa.experiments.assignment.numbers import NumbersError, contact_sign_ups, numbers_report, read_via_skill06  # noqa: E402
from ufa.journeys.forms import proofs  # noqa: E402

READ_AT = "2026-12-22T14:30:00Z"


def standin_read(numbers_list):
    """A Skill 6 stand-in whose split read answers these numbers."""
    skill06 = stand_ins.ModuleStandIn("skill06")
    skill06.outputs["convert_flow.split_read"] = {
        "objects": [], "receipt": None, "by_hand": [], "numbers": list(numbers_list)}
    cmd = support.command("convert_flow.split_read")
    read = read_via_skill06(skill06, cmd)
    return read, skill06


class TestConvertAndFlowSource(unittest.TestCase):
    def test_visits_and_signups_come_from_convert_and_flow_read_through_skill6(self):
        World = support.load_f25_world()
        with World() as w:
            read = read_via_skill06(w.module, w.ask("convert_flow.split_read"))
            self.assertIsNotNone(read)
            self.assertEqual("done", read["result"]["state"])
            self.assertEqual([{"version": "A", "visits": 10, "sign_ups": 1}, {"version": "B", "visits": 11, "sign_ups": 2}],
                             read["numbers"])
            self.assertEqual(READ_AT, read["read_at"])
            self.assertEqual(1, len(w.recipe_calls("funnels.split_stats")))
        report = numbers_report(support.example("destination"), "solo", skill06_read=read)
        self.assertEqual(["A", "B"], report["versions"])
        self.assertEqual({"A": 10, "B": 11}, report["visits"])
        self.assertEqual("convert_and_flow", report["visits_source"])
        self.assertEqual(READ_AT, report["visits_read_at"])
        self.assertEqual({"A": 1, "B": 2}, report["sign_ups"])
        self.assertEqual("split_numbers", report["sign_ups_source"])
        self.assertFalse(report["sign_ups_given_by_owner"])
        self.assertIn("not proven", report["sign_ups_reason"])
        self.assertIn("version_mark_arrives", report["sign_ups_reason"])
        self.assertIn("split numbers", report["sign_ups_reason"])
        self.assertEqual("audience", report["page_role"])
        self.assertFalse(report["visits_includes_passed_on"])
        self.assertIsNone(report["visits_note"])
        self.assertEqual([], report["missing"])
        self.assertFalse(report["decision_frozen"])
        self.assertIsNone(report["frozen_reason"])
        self.assertTrue(any("Visits source: convert_and_flow" in line for line in report["lines"]))
        self.assertTrue(any("Sign-ups source: split_numbers" in line for line in report["lines"]))

    def test_a_skill6_read_that_fails_or_is_left_by_hand_counts_nothing(self):
        World = support.load_f25_world()
        with World() as w:
            w.fake.fail_operations["funnels.split_stats"] = ("NEEDS_VERIFICATION", "the numbers table was not read")
            self.assertIsNone(read_via_skill06(w.module, w.ask("convert_flow.split_read")))
        by_hand, _ = standin_read([{"version": "A", "visits": 10, "sign_ups": 1}, {"version": "B", "visits": 11, "sign_ups": 2}])
        self.assertIsNotNone(by_hand, "a plain stand-in read works before it is overridden")
        skill06 = stand_ins.ModuleStandIn("skill06")
        skill06.outputs["convert_flow.split_read"] = {
            "objects": [], "receipt": None, "by_hand": ["Open the Stats tab and read the two lines."],
            "numbers": [{"version": "A", "visits": 10, "sign_ups": 1}, {"version": "B", "visits": 11, "sign_ups": 2}]}
        self.assertIsNone(read_via_skill06(skill06, support.command("convert_flow.split_read")))
        refusing = stand_ins.ModuleStandIn("skill06", world="refuses")
        self.assertIsNone(read_via_skill06(refusing, support.command("convert_flow.split_read")))
        no_answer = stand_ins.ModuleStandIn("skill06", world="no_answer")
        self.assertIsNone(read_via_skill06(no_answer, support.command("convert_flow.split_read")))

    def test_a_missing_read_is_reported_not_counted_never_zero_and_freezes_decisions(self):
        report = numbers_report(support.example("destination"), "solo")
        self.assertEqual({"A": None, "B": None}, report["visits"])
        self.assertEqual({"A": None, "B": None}, report["sign_ups"])
        self.assertEqual("not_counted", report["visits_source"])
        self.assertEqual("not_counted", report["sign_ups_source"])
        self.assertIsNone(report["visits_read_at"])
        self.assertEqual(4, len(report["missing"]))
        self.assertTrue(all("not counted" in line for line in report["missing"]))
        self.assertTrue(report["decision_frozen"])
        self.assertIn("frozen", report["frozen_reason"])
        self.assertTrue(any("not counted" in line for line in report["lines"]))
        for value in list(report["visits"].values()) + list(report["sign_ups"].values()):
            self.assertIsNone(value, "a missing read is never shown as zero")
        self.assertNotIn(" 0", report["lines"][0])

    def test_a_partly_missing_read_keeps_the_missing_version_null_and_freezes(self):
        read = {"numbers": [{"version": "A", "visits": None, "sign_ups": None},
                            {"version": "B", "visits": 5, "sign_ups": 1}], "read_at": READ_AT}
        report = numbers_report(support.example("destination"), "solo", skill06_read=read)
        self.assertEqual({"A": None, "B": 5}, report["visits"])
        self.assertEqual("convert_and_flow", report["visits_source"])
        self.assertEqual({"A": None, "B": None}, report["sign_ups"],
                         "a split sign-up count with a missing version is not used in part")
        self.assertEqual("not_counted", report["sign_ups_source"])
        self.assertTrue(report["decision_frozen"])
        self.assertIn("Visits for solo version A: not counted.", report["missing"])
        self.assertIn("Sign-ups for solo version A: not counted.", report["missing"])
        self.assertIn("Sign-ups for solo version B: not counted.", report["missing"])
        partial = {"numbers": [{"version": "A", "visits": 10, "sign_ups": 1}], "read_at": READ_AT}
        report = numbers_report(support.example("destination"), "solo", skill06_read=partial)
        self.assertEqual({"A": 10, "B": None}, report["visits"])
        self.assertTrue(report["decision_frozen"])

    def test_owner_given_numbers_are_labelled_so_with_their_date(self):
        owner = {"visits": {"A": 12, "B": 7}, "sign_ups": {"A": 1, "B": 2}, "read_at": READ_AT}
        report = numbers_report(support.example("destination"), "solo", owner_given=owner)
        self.assertEqual({"A": 12, "B": 7}, report["visits"])
        self.assertEqual("given_by_owner", report["visits_source"])
        self.assertEqual(READ_AT, report["visits_read_at"])
        self.assertEqual({"A": 1, "B": 2}, report["sign_ups"])
        self.assertEqual("split_numbers", report["sign_ups_source"])
        self.assertTrue(report["sign_ups_given_by_owner"])
        self.assertIn(f"given by the owner on {READ_AT}", report["sign_ups_reason"])
        self.assertFalse(report["decision_frozen"])
        only_visits = {"visits": {"A": 4, "B": 4}, "read_at": READ_AT}
        report = numbers_report(support.example("destination"), "solo", owner_given=only_visits)
        self.assertEqual({"A": 4, "B": 4}, report["visits"])
        self.assertEqual({"A": None, "B": None}, report["sign_ups"])
        self.assertTrue(report["decision_frozen"])

    def test_split_visits_with_owner_given_signups_are_labelled_and_merged(self):
        read = {"numbers": [{"version": "A", "visits": 10, "sign_ups": None},
                            {"version": "B", "visits": 11, "sign_ups": None}], "read_at": READ_AT}
        report = numbers_report(support.example("destination"), "solo", skill06_read=read,
                                owner_given={"sign_ups": {"A": 1, "B": 2}, "read_at": READ_AT})
        self.assertEqual({"A": 10, "B": 11}, report["visits"])
        self.assertEqual("convert_and_flow", report["visits_source"])
        self.assertEqual({"A": 1, "B": 2}, report["sign_ups"])
        self.assertEqual("split_numbers", report["sign_ups_source"])
        self.assertTrue(report["sign_ups_given_by_owner"])
        self.assertIn(f"given by the owner on {READ_AT}", report["sign_ups_reason"])
        self.assertFalse(report["decision_frozen"])

    def test_owner_given_numbers_must_carry_a_date_and_every_version(self):
        bad_cases = [
            {"visits": {"A": 1, "B": 2}},
            {"read_at": READ_AT},
            {"visits": {"A": 1, "B": 2}, "read_at": "yesterday"},
            {"visits": {"A": 1}, "read_at": READ_AT},
            {"visits": {"A": 1, "B": 2, "C": 3}, "read_at": READ_AT},
            {"visits": {"A": -1, "B": 2}, "read_at": READ_AT},
            {"visits": {"A": True, "B": 2}, "read_at": READ_AT},
            {"visits": {"A": 1.5, "B": 2}, "read_at": READ_AT},
            {"visits": "forty", "read_at": READ_AT},
            {"visits": {"A": 1, "B": 2}, "sign_ups": {"A": 1}, "read_at": READ_AT},
        ]
        for owner in bad_cases:
            with self.subTest(owner=owner), self.assertRaises(NumbersError):
                numbers_report(support.example("destination"), "solo", owner_given=owner)

    def test_the_main_pages_visits_are_marked_as_including_people_passed_on(self):
        owner = {"visits": {"A": 40}, "sign_ups": {"A": 5}, "read_at": READ_AT}
        main = numbers_report(support.example("destination"), "main", owner_given=owner)
        self.assertEqual("main", main["page_role"])
        self.assertEqual({"A": 40}, main["visits"])
        self.assertTrue(main["visits_includes_passed_on"])
        self.assertEqual("includes people passed on", main["visits_note"])
        self.assertTrue(any("includes people passed on" in line for line in main["lines"]))
        self.assertFalse(main["decision_frozen"])
        solo = numbers_report(support.example("destination"), "solo",
                              owner_given={"visits": {"A": 4, "B": 5}, "sign_ups": {"A": 1, "B": 1}, "read_at": READ_AT})
        self.assertFalse(solo["visits_includes_passed_on"])
        self.assertIsNone(solo["visits_note"])
        self.assertFalse(any("includes people passed on" in line for line in solo["lines"]))
        versions = [{"version": "A", "revision": 1, "page_id": "page-1"}, {"version": "B", "revision": 1, "page_id": "page-2"}]
        destination = support.dest([support.page("main", versions=versions)])
        under_test = numbers_report(destination, "main",
                                    owner_given={"visits": {"A": 20, "B": 22}, "sign_ups": {"A": 2, "B": 3}, "read_at": READ_AT})
        self.assertEqual({"A": 20, "B": 22}, under_test["visits"])
        self.assertTrue(under_test["visits_includes_passed_on"])
        self.assertEqual("includes people passed on", under_test["visits_note"])

    def test_a_page_not_in_the_destination_or_a_tampered_record_is_refused(self):
        with self.assertRaises(NumbersError):
            numbers_report(support.example("destination"), "ghost")
        tampered = support.snapshot(support.example("destination"))
        tampered["pages"][1]["rules"]["audience_tag"] = "not-approved"
        with self.assertRaises(records.ContractError):
            numbers_report(tampered, "solo")
        with self.assertRaises(NumbersError):
            numbers_report(support.snapshot(support.example("destination")), "solo", skill06_read="not a read")


class TestVersionMark(unittest.TestCase):
    def contacts(self):
        return [
            {"id": "contact-1", "tags": ["ufa-solo-a"]},
            {"id": "contact-2", "tags": ["ufa-solo-b"]},
            {"id": "contact-3", "tags": ["ufa-solo-a", "other"]},
            {"id": "contact-4", "tags": []},
            {"id": "contact-1", "tags": ["ufa-solo-a"]},
        ]

    def test_contact_sign_ups_count_each_contacts_own_version_mark_once(self):
        self.assertEqual({"A": 2, "B": 1}, contact_sign_ups("solo", self.contacts()))
        with self.assertRaises(NumbersError):
            contact_sign_ups("solo", [{"id": "contact-1", "tags": ["ufa-solo-a", "ufa-solo-b"]}])
        with self.assertRaises(NumbersError):
            contact_sign_ups("solo", [{"id": "contact-1"}])
        with self.assertRaises(NumbersError):
            contact_sign_ups("solo", ["not a contact"])

    def test_unproven_version_mark_never_used_and_the_report_says_which_source(self):
        read, _ = standin_read([{"version": "A", "visits": 10, "sign_ups": 1}, {"version": "B", "visits": 11, "sign_ups": 2}])
        store = stand_ins.StoreStandIn()
        report = numbers_report(support.example("destination"), "solo", skill06_read=read,
                                contact_sign_ups={"A": 2, "B": 1}, store=store, client_id="client-a", run_id="run-a")
        self.assertEqual({"A": 1, "B": 2}, report["sign_ups"], "the unproven contact marks are not used")
        self.assertEqual("split_numbers", report["sign_ups_source"])
        self.assertIn("not proven", report["sign_ups_reason"])
        self.assertIn("not used", report["sign_ups_reason"])
        self.assertNotIn("version_mark", report["sign_ups_reason"].split("(")[0])
        explicit = numbers_report(support.example("destination"), "solo", skill06_read=read,
                                  contact_sign_ups={"A": 2, "B": 1}, version_mark_trusted=False)
        self.assertEqual({"A": 1, "B": 2}, explicit["sign_ups"])
        self.assertEqual("split_numbers", explicit["sign_ups_source"])

    def test_proven_version_mark_on_the_approved_test_location_is_used_and_explained(self):
        read, _ = standin_read([{"version": "A", "visits": 10, "sign_ups": 1}, {"version": "B", "visits": 11, "sign_ups": 2}])
        store, clock = stand_ins.StoreStandIn(), stand_ins.Clock()
        proofs.prove(store, client_id="client-a", workspace_id="workspace-a", location_id="location-a", run_id="run-a",
                     approved_location_id="location-a", proof_id=proofs.VERSION_MARK_ARRIVES,
                     evidence="runs/run-a/proofs/version-mark.txt", now=clock)
        report = numbers_report(support.example("destination"), "solo", skill06_read=read,
                                contact_sign_ups={"A": 2, "B": 1}, store=store, client_id="client-a", run_id="run-a")
        self.assertEqual({"A": 2, "B": 1}, report["sign_ups"])
        self.assertEqual("version_mark", report["sign_ups_source"])
        self.assertIn("proven", report["sign_ups_reason"])
        self.assertIn("version marks", report["sign_ups_reason"])
        self.assertFalse(report["decision_frozen"])
        self.assertEqual({"A": 10, "B": 11}, report["visits"])
        # a proof recorded for another run does not count for this run
        store_other, clock = stand_ins.StoreStandIn(), stand_ins.Clock()
        proofs.prove(store_other, client_id="client-a", workspace_id="workspace-a", location_id="location-a",
                     run_id="run-b", approved_location_id="location-a", proof_id=proofs.VERSION_MARK_ARRIVES,
                     evidence="runs/run-b/proofs/version-mark.txt", now=clock)
        unproven = numbers_report(support.example("destination"), "solo", skill06_read=read,
                                  contact_sign_ups={"A": 2, "B": 1}, store=store_other, client_id="client-a", run_id="run-a")
        self.assertEqual("split_numbers", unproven["sign_ups_source"])
        self.assertEqual({"A": 1, "B": 2}, unproven["sign_ups"])

    def test_a_proven_mark_without_contact_counts_falls_back_to_split_numbers_and_says_so(self):
        read, _ = standin_read([{"version": "A", "visits": 10, "sign_ups": 1}, {"version": "B", "visits": 11, "sign_ups": 2}])
        report = numbers_report(support.example("destination"), "solo", skill06_read=read, version_mark_trusted=True)
        self.assertEqual({"A": 1, "B": 2}, report["sign_ups"])
        self.assertEqual("split_numbers", report["sign_ups_source"])
        self.assertIn("no contact version-mark counts", report["sign_ups_reason"])

    def test_a_page_with_only_version_a_uses_its_own_counts(self):
        destination = support.dest([support.page("main"), support.page("single", {"audience_tag": "solo"})], tags=("solo",))
        read, _ = standin_read([{"version": "A", "visits": 9, "sign_ups": 2}, {"version": "B", "visits": 4, "sign_ups": 1}])
        report = numbers_report(destination, "single", skill06_read=read, contact_sign_ups={"A": 3, "B": 8},
                                version_mark_trusted=True)
        self.assertEqual(["A"], report["versions"])
        self.assertEqual({"A": 9}, report["visits"])
        self.assertEqual({"A": 3}, report["sign_ups"])
        self.assertEqual("version_mark", report["sign_ups_source"])
        with self.assertRaises(NumbersError):
            numbers_report(destination, "single", skill06_read=read, contact_sign_ups={"B": 8},
                           version_mark_trusted=True)


class TestNoVisitStore(unittest.TestCase):
    def test_the_report_writes_no_store_record_and_the_module_keeps_no_visit_store(self):
        read, _ = standin_read([{"version": "A", "visits": 10, "sign_ups": 1}, {"version": "B", "visits": 11, "sign_ups": 2}])
        store = stand_ins.StoreStandIn()
        numbers_report(support.example("destination"), "solo", skill06_read=read, store=store,
                       client_id="client-a", run_id="run-a")
        self.assertEqual({}, store._state["records"], "the report writes nothing to the store")
        source = (ENGINE / "ufa" / "experiments" / "assignment" / "numbers.py").read_text(encoding="utf-8")
        self.assertNotIn(".put(", source)
        self.assertNotIn("emit(", source)
        self.assertNotIn("sqlite", source.lower())
        self.assertNotIn("INSERT", source)
        self.assertIsNone(re.search(r"\b(reviewer|crawler|bot)\b", source.lower()))


if __name__ == "__main__":
    unittest.main()
