"""F17-A1, F17-A2, F17-A3: dynamic combinations, frozen rotation, delivery level and ad-test claims
(ufa.campaign.creative_matrix)."""
import sys
import unittest
from itertools import product
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from ufa.core.contracts import contract_tests, records, stand_ins  # noqa: E402
from ufa.core.contracts.interfaces import NoClient, Refusal  # noqa: E402
from ufa.campaign.creative_matrix import (CONTROLLED_SUPPORT, MIN_DAYS_OF_DATA, ROTATION_KIND, CreativeMix,  # noqa: E402
                                          allowed_combinations, assess_ad_results, combination_problems, compatible,
                                          controlled_plan, controlled_support, delivery_report, freeze_rotation,
                                          log_optimize_for_me, rotation_balance, rotation_changes, split_incompatible)

SHA = "0" * 64


def picture(number):
    return {"media_id": f"media-{number}", "file": f"runs/run-a/pictures/ad-{number}.png", "sha256": SHA,
            "address": f"https://media.example.com/ad-{number}.png"}


def creative(creative_id, promise_id="promise-1", *, headline=None, text=None, image=True, compatible_with=(),
             revision=1, client_id="client-a", run_id="run-a"):
    """A valid Creative (F12): one ad's real headline, body and picture, and the mix it allows."""
    number = creative_id.rsplit("-", 1)[-1]
    return records.new("creative", client_id=client_id, workspace_id="workspace-a", location_id="location-a",
                       run_id=run_id, creative_id=creative_id, revision=revision, job_id="ad-job-1",
                       promise_id=promise_id,
                       approved_text=text or f"Body for {creative_id}. Free class on Thursday.",
                       headline=headline or f"Headline for {creative_id}", overlay=f"Overlay for {creative_id}",
                       image=picture(number) if image else None, usage_scope="This client's own ads and pages",
                       goal="Registrations", audience="Solo owners", destination_ids=["destination-1"],
                       compatible_with=list(compatible_with))


def eight_combo_creatives():
    """Two mutually compatible creatives of one promise: 2 headlines x 2 bodies x 2 pictures = 8 mixes."""
    return [
        creative("creative-1", headline="Your book, outlined tonight",
                 text="Outline your book in one evening. Free class on Thursday.", compatible_with=["creative-2"]),
        creative("creative-2", headline="Three chapters by Friday",
                 text="Bring your book idea to Thursday's free class.", compatible_with=["creative-1"]),
    ]


class TestCreativeMixInterface(contract_tests.CONTRACT_TESTS["creative_mix"], unittest.TestCase):
    """The real module passes the contract test F01 wrote for the `creative_mix` interface."""

    def make_ready(self):
        store = stand_ins.StoreStandIn()
        for creative_record in eight_combo_creatives():
            store.put("creative", creative_record)
        return CreativeMix(store)


class TestEightCombinationsAndMixedPromise(unittest.TestCase):
    """F17-A1: an eight-combination set is traced to its sources and a mixed promise never shares one."""

    def setUp(self):
        self.first, self.second = eight_combo_creatives()
        self.third = creative("creative-3", promise_id="promise-2", headline="Resume writing in a weekend",
                              text="A different promise entirely.", compatible_with=["creative-1", "creative-2"])
        self.creatives = [self.first, self.second, self.third]
        self.by_id = {record["creative_id"]: record for record in self.creatives}

    def test_two_compatible_creatives_make_exactly_eight_traced_combinations(self):
        found = allowed_combinations(self.creatives, "promise-1")
        triples = [(item["headline_from"], item["text_from"], item["picture_from"]) for item in found]
        self.assertEqual(8, len(triples))
        self.assertEqual(set(product(("creative-1", "creative-2"), repeat=3)), set(triples))
        for item in found:
            self.assertEqual(item, records.check_shape("combination", item))
            sources = [self.by_id[item[key]] for key in ("headline_from", "text_from", "picture_from")]
            self.assertEqual({"promise-1"}, {source["promise_id"] for source in sources})
            self.assertIsNotNone(self.by_id[item["picture_from"]]["image"])
        # every one of the eight mixes traces back to that source creative's own real words and picture
        traced = {(self.by_id[item["headline_from"]]["headline"],
                   self.by_id[item["text_from"]]["approved_text"],
                   self.by_id[item["picture_from"]]["image"]["address"]) for item in found}
        self.assertEqual(8, len(traced))
        wanted = ("Your book, outlined tonight", "Bring your book idea to Thursday's free class.",
                  picture("2")["address"])
        self.assertIn(wanted, traced)
        own = next(item for item in found
                   if (item["headline_from"], item["text_from"], item["picture_from"]) == ("creative-1", "creative-2", "creative-2"))
        self.assertEqual(wanted, (self.by_id[own["headline_from"]]["headline"],
                                  self.by_id[own["text_from"]]["approved_text"],
                                  self.by_id[own["picture_from"]]["image"]["address"]))

    def test_a_mixed_promise_is_split_and_never_shares_a_combination(self):
        groups = split_incompatible(self.creatives)
        self.assertEqual([["creative-1", "creative-2"], ["creative-3"]],
                         [[member["creative_id"] for member in group] for group in groups])
        self.assertFalse(compatible(self.first, self.third), "two promises are never compatible, even when named")
        promise_one = allowed_combinations(self.creatives, "promise-1")
        self.assertEqual(8, len(promise_one))
        self.assertTrue(all("creative-3" not in item.values() for item in promise_one))
        self.assertEqual([{"headline_from": "creative-3", "text_from": "creative-3", "picture_from": "creative-3"}],
                         allowed_combinations(self.creatives, "promise-2"))

    def test_a_mixed_promise_through_the_interface_keeps_clients_and_promises_apart(self):
        store = stand_ins.StoreStandIn()
        for record in self.creatives:
            store.put("creative", record)
        mix = CreativeMix(store)
        found = mix.allowed("client-a", "run-a", "promise-1")
        self.assertEqual(8, len(found))
        self.assertTrue(all("creative-3" not in item.values() for item in found))
        self.assertEqual(1, len(mix.allowed("client-a", "run-a", "promise-2")))
        self.assertIsNone(mix.allowed("client-a", "run-a", "promise-9"))
        self.assertIsNone(mix.allowed("client-b", "run-a", "promise-1"))
        for blank in ("", None):
            with self.assertRaises(NoClient):
                mix.allowed(blank, "run-a", "promise-1")
        with self.assertRaises(Refusal):
            mix.allowed("client-a", "run-a", "")
        with self.assertRaises(records.ContractError):
            allowed_combinations([{"schema_version": "1.0", "creative_id": "creative-1"}], "promise-1")

    def test_incompatible_sets_are_split_before_any_combination_is_made(self):
        first = creative("creative-1", compatible_with=["creative-2"])
        second = creative("creative-2", compatible_with=["creative-1"])
        alone = creative("creative-4", compatible_with=[])
        names_one_way = creative("creative-5", compatible_with=["creative-6"])
        not_named_back = creative("creative-6", compatible_with=[])
        creatives = [first, second, alone, names_one_way, not_named_back]
        groups = split_incompatible(creatives)
        self.assertEqual([["creative-1", "creative-2"], ["creative-4"], ["creative-5"], ["creative-6"]],
                         [[member["creative_id"] for member in group] for group in groups])
        self.assertFalse(compatible(names_one_way, not_named_back), "one-way naming is not a mix")
        group_of = {member["creative_id"]: index for index, group in enumerate(groups) for member in group}
        found = allowed_combinations(creatives, "promise-1")
        self.assertEqual(11, len(found), "8 from the pair plus one own mix for each of the three singletons")
        for item in found:
            self.assertEqual(1, len({group_of[item[key]] for key in ("headline_from", "text_from", "picture_from")}),
                             "no combination crosses a compatible set")

    def test_every_combination_is_validated_against_its_promise(self):
        for item in allowed_combinations(self.creatives, "promise-1"):
            self.assertEqual([], combination_problems(item, self.creatives), item)
        mixed = {"headline_from": "creative-1", "text_from": "creative-3", "picture_from": "creative-1"}
        self.assertTrue(any("different promises" in why for _, why in combination_problems(mixed, self.creatives)))
        mixed_picture = {"headline_from": "creative-1", "text_from": "creative-2", "picture_from": "creative-3"}
        self.assertTrue(combination_problems(mixed_picture, self.creatives))
        unknown = {"headline_from": "creative-9", "text_from": "creative-1", "picture_from": "creative-1"}
        self.assertTrue(any("creative-9" in why for _, why in combination_problems(unknown, self.creatives)))
        apart = [creative("creative-1", compatible_with=[]), creative("creative-2", compatible_with=[])]
        cross = {"headline_from": "creative-1", "text_from": "creative-2", "picture_from": "creative-1"}
        self.assertTrue(any("may not be mixed" in why for _, why in combination_problems(cross, apart)))
        unpictured = creative("creative-7", image=False)
        no_picture = {"headline_from": "creative-7", "text_from": "creative-7", "picture_from": "creative-7"}
        self.assertTrue(any("no stored picture" in why for _, why in combination_problems(no_picture, [unpictured])))
        self.assertTrue(combination_problems({"headline_from": "creative-1"}, self.creatives))

    def test_a_creative_without_a_picture_gives_headline_and_body_but_no_picture(self):
        first = creative("creative-1", compatible_with=["creative-2", "creative-7"])
        second = creative("creative-2", compatible_with=["creative-1", "creative-7"])
        unpictured = creative("creative-7", image=False, compatible_with=["creative-1", "creative-2"])
        found = allowed_combinations([first, second, unpictured], "promise-1")
        self.assertEqual(18, len(found), "3 headlines x 3 bodies x 2 pictures")
        self.assertTrue(all(item["picture_from"] != "creative-7" for item in found))
        self.assertIn("creative-7", {item["headline_from"] for item in found})
        self.assertIn("creative-7", {item["text_from"] for item in found})
        self.assertEqual([], allowed_combinations([creative("creative-8", image=False)], "promise-1"),
                         "no picture means no image, headline and body combination")


class TestFrozenRotation(unittest.TestCase):
    """Freeze allowed rotation and detect a changed mix that puts decisions on hold."""

    def setUp(self):
        self.now = stand_ins.Clock()
        self.store = stand_ins.StoreStandIn(now=self.now)
        self.first, self.second = eight_combo_creatives()
        self.store.put("creative", self.first)
        self.store.put("creative", self.second)

    def test_freezing_keeps_the_allowed_rotation_once(self):
        plan = freeze_rotation(self.store, "client-a", "run-a", "promise-1", now=self.now)
        self.assertEqual(plan, records.check("stored_record", plan))
        self.assertEqual((ROTATION_KIND, "run-a:promise-1", 1, 1),
                         (plan["kind"], plan["record_id"], plan["revision"], len(self.store.find("client-a", ROTATION_KIND, run_id="run-a"))))
        body = plan["body"]
        self.assertEqual(("promise-1", ["creative-1", "creative-2"], 8),
                         (body["promise_id"], body["creative_ids"], body["combination_count"]))
        self.assertEqual([["creative-1", "creative-2"]], body["groups"])
        self.assertEqual({"creative-1": 1, "creative-2": 1}, body["creative_revisions"])
        self.assertEqual(allowed_combinations([self.first, self.second], "promise-1"), body["combinations"])
        self.assertEqual("2026-12-22T14:30:00Z", body["frozen_at"])
        self.assertEqual(plan, freeze_rotation(self.store, "client-a", "run-a", "promise-1", now=self.now))
        self.assertEqual(1, len(self.store.find("client-a", ROTATION_KIND, run_id="run-a")),
                         "freezing the same mix again writes nothing")
        status = rotation_changes(self.store, "client-a", "run-a", "promise-1")
        self.assertEqual((True, False, [], [], [], []),
                         (status["frozen"], status["changed"], status["added_creatives"], status["retired_creatives"],
                          status["added_combinations"], status["removed_combinations"]))

    def test_a_changed_mix_is_detected_and_refused_until_a_new_plan_is_made(self):
        freeze_rotation(self.store, "client-a", "run-a", "promise-1", now=self.now)
        self.store.put("creative", creative("creative-2", compatible_with=[], revision=2))
        status = rotation_changes(self.store, "client-a", "run-a", "promise-1")
        self.assertEqual((True, True), (status["frozen"], status["changed"]))
        self.assertEqual(([], []), (status["added_creatives"], status["retired_creatives"]))
        self.assertEqual([], status["added_combinations"])
        self.assertEqual(6, len(status["removed_combinations"]), "the six mixes using both creatives are gone")
        self.assertIn("on hold", status["line"])
        with self.assertRaises(Refusal):
            freeze_rotation(self.store, "client-a", "run-a", "promise-1", now=self.now)

    def test_a_retired_creative_is_reported_as_retired(self):
        freeze_rotation(self.store, "client-a", "run-a", "promise-1", now=self.now)
        status = rotation_changes(self.store, "client-a", "run-a", "promise-1", creatives=[self.first])
        self.assertEqual((True, True, ["creative-2"]), (status["frozen"], status["changed"], status["retired_creatives"]))
        self.assertEqual(7, len(status["removed_combinations"]))
        self.assertEqual([], status["added_combinations"])

    def test_no_plan_is_not_frozen_and_bad_inputs_are_refused(self):
        empty = rotation_changes(self.store, "client-a", "run-a", "promise-1")
        self.assertEqual((False, False, [], []), (empty["frozen"], empty["changed"], empty["added_combinations"], empty["removed_combinations"]))
        self.assertIn("No rotation is frozen", empty["line"])
        with self.assertRaises(Refusal):
            freeze_rotation(self.store, "client-a", "run-a", "promise-2", now=self.now)
        for blank in ("", None):
            with self.assertRaises(NoClient):
                freeze_rotation(self.store, blank, "run-a", "promise-1", now=self.now)
            with self.assertRaises(NoClient):
                rotation_changes(self.store, blank, "run-a", "promise-1")
        with self.assertRaises(Refusal):
            freeze_rotation(self.store, "client-a", "run-a", "", now=self.now)
        with self.assertRaises(Refusal):
            rotation_changes(self.store, "client-a", "run-a", "promise-1",
                             creatives=[creative("creative-9", client_id="client-b")])

    def test_the_plan_takes_the_runs_scope_from_its_campaign(self):
        self.store.put("campaign", contract_tests.example("campaign", location_id="location-c"))
        plan = freeze_rotation(self.store, "client-a", "run-a", "promise-1", now=self.now)
        self.assertEqual(("workspace-a", "location-c"), (plan["workspace_id"], plan["location_id"]))


class TestMissingPerCreativeDelivery(unittest.TestCase):
    """F17-A2: missing per-creative delivery stays group-level, with no number invented for a creative."""

    GROUP = {"impressions": 1000, "clicks": 40, "spend": {"amount_minor": 5000, "currency": "USD"}, "results": 10}

    def test_no_per_creative_report_stays_at_group_level(self):
        report = delivery_report(self.GROUP)
        self.assertEqual(("group", self.GROUP, [], False),
                         (report["level"], report["group"], report["creatives"], report["combination_level"]))
        self.assertIn("group level", report["line"])
        self.assertEqual(report, delivery_report(self.GROUP, []))

    def test_missing_delivery_for_one_creative_keeps_the_whole_report_group_level(self):
        rows = [
            {"creative_id": "creative-1", "impressions": 600, "clicks": 24, "spend": {"amount_minor": 3000, "currency": "USD"}, "results": 6},
            {"creative_id": "creative-2", "impressions": None, "clicks": None, "spend": None, "results": None},
        ]
        report = delivery_report(self.GROUP, rows)
        self.assertEqual("group", report["level"])
        self.assertEqual(["creative-2"], report["missing_per_creative"])
        self.assertEqual(self.GROUP, report["group"], "the group total stays exactly as reported")
        self.assertEqual([{"creative_id": "creative-1", "delivered": None, "missing": False},
                          {"creative_id": "creative-2", "delivered": None, "missing": True}], report["creatives"])
        self.assertTrue(all(row["delivered"] is None for row in report["creatives"]),
                        "no share, no nought and no group number is put on a creative")
        self.assertFalse(report["combination_level"])

    def test_an_omitted_metric_counts_as_missing_delivery(self):
        rows = [{"creative_id": "creative-1", "impressions": 600, "clicks": 24, "spend": {"amount_minor": 3000, "currency": "USD"}},
                {"creative_id": "creative-2", "impressions": 400, "clicks": 16, "spend": {"amount_minor": 2000, "currency": "USD"}}]
        report = delivery_report(self.GROUP, rows)
        self.assertEqual(("group", ["creative-1", "creative-2"]), (report["level"], report["missing_per_creative"]))
        self.assertEqual(2, len(report["creatives"]))

    def test_complete_per_creative_delivery_is_reported_but_never_at_combination_level(self):
        rows = [
            {"creative_id": "creative-1", "impressions": 600, "clicks": 24, "spend": {"amount_minor": 3000, "currency": "USD"}, "results": 6},
            {"creative_id": "creative-2", "impressions": 400, "clicks": 16, "spend": {"amount_minor": 2000, "currency": "USD"}, "results": 4},
        ]
        report = delivery_report(self.GROUP, rows)
        self.assertEqual("creative", report["level"])
        self.assertEqual([], report["missing_per_creative"])
        self.assertEqual([6, 4], [row["delivered"]["results"] for row in report["creatives"]])
        self.assertFalse(report["combination_level"],
                         "a platform report never says which exact combination a visitor saw")

    def test_a_row_without_a_creative_id_is_refused(self):
        with self.assertRaises(Refusal):
            delivery_report("not a dict")
        for row in ({"impressions": 1, "clicks": 1, "spend": 1, "results": 1},
                    {"creative_id": "", "impressions": 1, "clicks": 1, "spend": 1, "results": 1},
                    "creative-1"):
            with self.assertRaises(Refusal):
                delivery_report(self.GROUP, [row])


def arm(creative_id, exclusive_group="group-a", *, destination_id="destination-1", goal="Registrations",
        start="2026-12-22", end="2026-12-29", impressions=500, results=12):
    return {"creative_id": creative_id, "exclusive_group": exclusive_group, "destination_id": destination_id,
            "goal": goal, "start": start, "end": end, "audience": "Solo owners", "impressions": impressions,
            "results": results}


class TestNoCausalClaimFromUnequalRotation(unittest.TestCase):
    """F17-A3: unequal rotation never gives a causal claim; controlled comparisons only where supported."""

    def test_unequal_rotation_never_gives_a_causal_claim(self):
        arms = [arm("creative-1", "group-a", impressions=900, results=12),
                arm("creative-2", "group-b", impressions=100, results=5)]
        found = assess_ad_results(arms, channel="meta")
        self.assertEqual(("observed", False, None, "creative-1", "unequal"),
                         (found["claim"], found["causal_claim"], found["winner"], found["stronger_observed"], found["rotation"]))
        self.assertTrue(found["propose_controlled_test"])
        self.assertEqual("Show the stronger observed result and propose a matched controlled test.", found["next_step"])
        reasons = " ".join(found["reasons"])
        self.assertIn("automatic rotation", reasons)
        self.assertIn("unevenly", reasons)
        self.assertIn("never proof of cause", reasons)

    def test_equal_rotation_from_automatic_delivery_is_still_only_observed(self):
        arms = [arm("creative-1", "group-a", impressions=500, results=12),
                arm("creative-2", "group-b", impressions=500, results=5)]
        found = assess_ad_results(arms, channel="meta")
        self.assertEqual(("observed", False, None, "creative-1", "equal"),
                         (found["claim"], found["causal_claim"], found["winner"], found["stronger_observed"], found["rotation"]))
        self.assertTrue(found["propose_controlled_test"])

    def test_a_matched_controlled_comparison_on_a_supported_platform_may_name_a_winner(self):
        arms = [arm("creative-1", "group-a", results=12), arm("creative-2", "group-b", results=5)]
        plan = controlled_plan("meta", arms, assignment_confirmed=True, outcome_reporting_confirmed=True)
        self.assertTrue(plan["allowed"], plan["reasons"])
        self.assertEqual(("meta", ["creative-1", "creative-2"]), (plan["channel"], plan["creative_ids"]))
        found = assess_ad_results(arms, channel="meta", comparison=plan)
        self.assertEqual(("causal", True, "creative-1", True, "equal"),
                         (found["claim"], found["causal_claim"], found["winner"], found["controlled"], found["rotation"]))
        self.assertIsNone(found["next_step"])
        self.assertFalse(found["propose_controlled_test"])

    def test_a_controlled_plan_with_unequal_rotation_still_makes_no_causal_claim(self):
        arms = [arm("creative-1", "group-a", impressions=900, results=12),
                arm("creative-2", "group-b", impressions=100, results=5)]
        plan = controlled_plan("meta", arms, assignment_confirmed=True, outcome_reporting_confirmed=True)
        self.assertTrue(plan["allowed"])
        found = assess_ad_results(arms, channel="meta", comparison=plan)
        self.assertEqual(("observed", False, None, "creative-1", "unequal"),
                         (found["claim"], found["causal_claim"], found["winner"], found["stronger_observed"], found["rotation"]))
        self.assertIn("unevenly", " ".join(found["reasons"]))

    def test_a_controlled_comparison_must_be_matched_exclusive_and_confirmed(self):
        good = [arm("creative-1", "group-a"), arm("creative-2", "group-b")]
        mismatched = [arm("creative-1", "group-a"), arm("creative-2", "group-b", destination_id="destination-2")]
        self.assertFalse(controlled_plan("meta", mismatched, assignment_confirmed=True, outcome_reporting_confirmed=True)["allowed"])
        self.assertIn("destination_id", " ".join(controlled_plan("meta", mismatched, assignment_confirmed=True, outcome_reporting_confirmed=True)["reasons"]))
        same_group = [arm("creative-1", "group-a"), arm("creative-2", "group-a")]
        plan = controlled_plan("meta", same_group, assignment_confirmed=True, outcome_reporting_confirmed=True)
        self.assertFalse(plan["allowed"])
        self.assertIn("mutually exclusive", " ".join(plan["reasons"]))
        missing_goal = [arm("creative-1", "group-a", goal=None), arm("creative-2", "group-b")]
        plan = controlled_plan("meta", missing_goal, assignment_confirmed=True, outcome_reporting_confirmed=True)
        self.assertFalse(plan["allowed"])
        self.assertIn("goal", " ".join(plan["reasons"]))
        for more, phrase in (({"assignment_confirmed": False, "outcome_reporting_confirmed": True}, "assignment is not confirmed"),
                             ({"assignment_confirmed": True, "outcome_reporting_confirmed": False}, "outcome reporting is not confirmed"),
                             ({"assignment_confirmed": False, "outcome_reporting_confirmed": False}, "assignment is not confirmed")):
            plan = controlled_plan("meta", good, **more)
            self.assertFalse(plan["allowed"])
            self.assertIn(phrase, " ".join(plan["reasons"]))
        for arms, phrase in (([arm("creative-1", "group-a")], "at least two arms"),
                             ([arm("creative-1", "group-a"), arm("creative-1", "group-b")], "different creatives")):
            plan = controlled_plan("meta", arms, assignment_confirmed=True, outcome_reporting_confirmed=True)
            self.assertFalse(plan["allowed"])
            self.assertIn(phrase, " ".join(plan["reasons"]))

    def test_controlled_comparisons_are_switched_off_where_the_platform_is_not_supported(self):
        self.assertEqual({"meta"}, {name for name, allowed in CONTROLLED_SUPPORT.items() if allowed})
        arms = [arm("creative-1", "group-a"), arm("creative-2", "group-b", results=5)]
        for channel in ("google_search", "youtube", "tiktok"):
            self.assertFalse(controlled_support(channel)["supported"])
            plan = controlled_plan(channel, arms, assignment_confirmed=True, outcome_reporting_confirmed=True)
            self.assertFalse(plan["allowed"], channel)
            self.assertIn("switched off", " ".join(plan["reasons"]))
            found = assess_ad_results(arms, channel=channel, comparison=plan)
            self.assertEqual(("observed", False, None, False, False),
                             (found["claim"], found["causal_claim"], found["winner"], found["supported_comparison"],
                              found["propose_controlled_test"]))
            self.assertIn("no supported controlled comparison", found["next_step"])

    def test_a_disallowed_plan_never_gives_a_causal_claim(self):
        arms = [arm("creative-1", "group-a"), arm("creative-2", "group-b", destination_id="destination-2", results=5)]
        plan = controlled_plan("meta", arms, assignment_confirmed=True, outcome_reporting_confirmed=True)
        found = assess_ad_results(arms, channel="meta", comparison=plan)
        self.assertEqual(("observed", False, None), (found["claim"], found["causal_claim"], found["winner"]))
        self.assertIn("not matched", " ".join(found["reasons"]))

    def test_missing_results_or_a_tie_names_no_winner(self):
        missing = [arm("creative-1", "group-a", results=None), arm("creative-2", "group-b", results=5)]
        found = assess_ad_results(missing, channel="meta")
        self.assertEqual(("none", False, None, None), (found["claim"], found["causal_claim"], found["winner"], found["stronger_observed"]))
        self.assertIn("not counted", " ".join(found["reasons"]))
        tied = [arm("creative-1", "group-a", results=10), arm("creative-2", "group-b", results=10)]
        found = assess_ad_results(tied, channel="meta")
        self.assertEqual(("none", False, None, None), (found["claim"], found["causal_claim"], found["winner"], found["stronger_observed"]))
        self.assertIn("level", " ".join(found["reasons"]))

    def test_rotation_balance_and_bad_inputs(self):
        self.assertEqual("equal", rotation_balance([arm("creative-1", "group-a"), arm("creative-2", "group-b")]))
        self.assertEqual("unequal", rotation_balance([arm("creative-1", "group-a"), arm("creative-2", "group-b", impressions=100)]))
        for arms in ([], [arm("creative-1", "group-a")], [arm("creative-1", "group-a"), arm("creative-2", "group-b", impressions=None)],
                     [arm("creative-1", "group-a", impressions=0), arm("creative-2", "group-b", impressions=0)],
                     [arm("creative-1", "group-a", impressions=True), arm("creative-2", "group-b")]):
            self.assertEqual("unknown", rotation_balance(arms), arms)
        with self.assertRaises(Refusal):
            assess_ad_results([arm("creative-1", "group-a")], channel="meta")
        with self.assertRaises(Refusal):
            assess_ad_results([arm("creative-1", "group-a"), {"impressions": 10, "results": 1}], channel="meta")
        with self.assertRaises(Refusal):
            assess_ad_results([arm("creative-1", "group-a"), arm("creative-2", "group-b")], channel="")
        with self.assertRaises(Refusal):
            controlled_plan("meta", "not a list", assignment_confirmed=True, outcome_reporting_confirmed=True)


class TestOptimizeForMeLog(unittest.TestCase):
    """Freeze-and-log: Optimize for Me state and changes, only on the channels its guide covers."""

    META_ON = {"channel": "meta", "state": "on", "available_for_account": True,
               "changes": ["Rewrote the headline of the second ad.", "Removed two assets."]}

    def setUp(self):
        self.now = stand_ins.Clock()
        self.store = stand_ins.StoreStandIn(now=self.now)
        self.store.put("campaign", contract_tests.example("campaign"))

    def test_meta_and_google_search_activity_is_logged_once_per_observation(self):
        first = log_optimize_for_me(self.store, "client-a", "run-a", self.META_ON, now=self.now)
        self.assertEqual(first, records.check("stored_record", first))
        self.assertEqual(("optimize_for_me", "run-a:0001", 1), (first["kind"], first["record_id"], first["revision"]))
        body = first["body"]
        self.assertEqual(("meta", "on", True, self.META_ON["changes"], None, MIN_DAYS_OF_DATA, False, "2026-12-22T14:30:00Z"),
                         (body["channel"], body["state"], body["available_for_account"], body["changes"],
                          body["campaign_type"], body["min_days_of_data"], body["affects_page_test"], body["observed_at"]))
        self.assertEqual(first, log_optimize_for_me(self.store, "client-a", "run-a", dict(self.META_ON), now=self.now))
        self.assertEqual(1, len(self.store.find("client-a", "optimize_for_me", run_id="run-a")))
        self.now.forward(3600)
        self.assertEqual(first, log_optimize_for_me(self.store, "client-a", "run-a", dict(self.META_ON), now=self.now),
                         "an unchanged entry logged again is not a second activity")
        self.assertEqual(1, len(self.store.find("client-a", "optimize_for_me", run_id="run-a")))
        changed = {**self.META_ON, "changes": ["Rewrote the headline of the second ad.", "Removed a third asset."]}
        second = log_optimize_for_me(self.store, "client-a", "run-a", changed, now=self.now)
        self.assertEqual(("run-a:0002", "2026-12-22T15:30:00Z"), (second["record_id"], second["body"]["observed_at"]))
        self.assertEqual(2, len(self.store.find("client-a", "optimize_for_me", run_id="run-a")))
        search = {"channel": "google_search", "state": "off", "available_for_account": True,
                  "changes": ["Changed two headlines."], "campaign_type": "search"}
        third = log_optimize_for_me(self.store, "client-a", "run-a", search, now=self.now)
        self.assertEqual(("run-a:0003", "google_search", "off", "search"),
                         (third["record_id"], third["body"]["channel"], third["body"]["state"], third["body"]["campaign_type"]))

    def test_youtube_tiktok_and_performance_max_are_refused(self):
        for entry, phrase in (({**self.META_ON, "channel": "youtube"}, "does not cover youtube"),
                              ({**self.META_ON, "channel": "tiktok"}, "does not cover tiktok"),
                              ({**self.META_ON, "channel": "google_search", "campaign_type": "performance_max"}, "Performance Max"),
                              ({**self.META_ON, "campaign_type": "Performance Max"}, "Performance Max")):
            with self.assertRaises(Refusal) as caught:
                log_optimize_for_me(self.store, "client-a", "run-a", entry, now=self.now)
            self.assertIn(phrase, str(caught.exception))
        self.assertEqual([], self.store.find("client-a", "optimize_for_me", run_id="run-a"))

    def test_an_entry_is_validated_and_scoped_to_one_client(self):
        bad_entries = [None, {}, {**self.META_ON, "state": "sometimes"}, {**self.META_ON, "available_for_account": "yes"},
                       {**self.META_ON, "available_for_account": None}, {**self.META_ON, "changes": "Rewrote a headline."},
                       {**self.META_ON, "changes": [""]}, {**self.META_ON, "changes": ["one\ntwo"]},
                       {**self.META_ON, "changes": ["x" * 301]}, {**self.META_ON, "note": "extra"},
                       {**self.META_ON, "channel": "email"}, {**self.META_ON, "campaign_type": ""}]
        for entry in bad_entries:
            with self.assertRaises(Refusal, msg=repr(entry)):
                log_optimize_for_me(self.store, "client-a", "run-a", entry, now=self.now)
        self.assertEqual([], self.store.find("client-a", "optimize_for_me", run_id="run-a"))
        for blank in ("", None):
            with self.assertRaises(NoClient):
                log_optimize_for_me(self.store, blank, "run-a", self.META_ON, now=self.now)
        with self.assertRaises(Refusal):
            log_optimize_for_me(self.store, "client-a", "", self.META_ON, now=self.now)
        with self.assertRaises(Refusal):
            log_optimize_for_me(self.store, "client-b", "run-a", self.META_ON, now=self.now)
        empty = stand_ins.StoreStandIn(now=self.now)
        with self.assertRaises(Refusal):
            log_optimize_for_me(empty, "client-a", "run-a", self.META_ON, now=self.now)


if __name__ == "__main__":
    unittest.main()
