"""F41 next best change: the backlog, the ranking and the F41-A1 refusals."""
import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from ufa.core.contracts import contract_tests, records, stand_ins, tables  # noqa: E402
from ufa.core.contracts.interfaces import NoClient, Refusal  # noqa: E402
from ufa.experiments.backlog import Recommendations, check_idea, recommend  # noqa: E402

example = contract_tests.example
shape = contract_tests.shape


def figure(name, value=42):
    return records.check_shape("figure", {"name": name, "value": value, "count": None, "denominator": None,
                                          "currency": None, "source": "Convert & Flow", "note": None})


def idea(**changes):
    base = {
        "candidate_id": "idea-1",
        "kind": "page",
        "step": "start",
        "changes": ["Move the main button into the first view."],
        "affected_group": "Solo owners",
        "kept_the_same": ["the ad", "the offer"],
        "reason": "Visits are healthy but few people start the form.",
        "evidence": "runs/run-a/numbers/week-51.json",
        "affected_per_week": 100,
        "recoverable_share": 0.2,
        "value_per_outcome": 10,
        "effort": 2,
        "target_metric": "registration",
        "quality_metric": "attendance",
        "repair": False,
        "page_key": "solo",
    }
    return {**base, **changes}


def ready(ideas=(), *, answers=None, experiments=None, creative_mix=None, period=None):
    now = stand_ins.Clock()
    store = stand_ins.StoreStandIn(now=now)
    store.put("campaign", example("campaign"))
    metrics = stand_ins.ModuleStandIn("metrics", now=now, answers=answers)
    module = Recommendations(store, metrics=metrics, experiments=experiments, creative_mix=creative_mix, period=period, now=now)
    for item in ideas:
        module.add_idea("client-a", "run-a", item)
    return module, store


class ActiveTests:
    def __init__(self, tests):
        self.tests = tests

    def active_test(self, client_id, run_id, page_key):
        return self.tests.get(page_key) if client_id == "client-a" else None


class Allowed:
    def __init__(self, mapping):
        self.mapping = mapping

    def allowed(self, client_id, run_id, promise_id):
        return self.mapping.get(promise_id) if client_id == "client-a" else None


class TestRecommendations(contract_tests.CONTRACT_TESTS["recommendations"], unittest.TestCase):
    """The frozen `recommendations` interface: next_change returns one stored recommendation for
    client-a and None for any other client."""

    def make_ready(self):
        module, _ = ready([idea(page_key=None, quality_metric="registrations")])
        return module


class TestF41Refusals(unittest.TestCase):
    """F41-A1: unsupported causal claims, uncontrolled simultaneous edits, hidden creative
    rewrites and cheap clicks at the expense of quality are all refused."""

    def refused(self, item, code, **context):
        context = {"figures": [figure("attendance", 0.8)], **context}
        node, refusal = check_idea(item, **context)
        self.assertIsNone(node)
        self.assertEqual(code, refusal["code"], refusal["reason"])
        return refusal

    def test_an_unsupported_causal_claim_is_rejected(self):
        for wording in ("Clicks fell because the headline is too long.",
                        "Sign-ups dropped due to the new form.",
                        "The shorter page leads to more starts."):
            self.refused(idea(reason=wording), "unsupported_causal_claim")
        self.refused(idea(causal_claim=True), "unsupported_causal_claim")
        node, refusal = check_idea(idea(causal_claim=True, support="controlled_test"),
                                   figures=[figure("attendance", 0.8)])
        self.assertIsNone(refusal)
        self.assertEqual("idea-1", node["candidate_id"], "a controlled test may state a cause")

    def test_uncontrolled_simultaneous_edits_are_rejected(self):
        two = idea(changes=["Move the button up.", "Shorten the headline."])
        self.refused(two, "uncontrolled_simultaneous_edits")
        running = example("experiment")
        self.refused(idea(page_key="solo"), "uncontrolled_simultaneous_edits", active_tests={"solo": running})
        node, refusal = check_idea(idea(page_key="main"), figures=[figure("attendance", 0.8)],
                                   active_tests={"solo": running})
        self.assertIsNone(refusal)
        self.assertEqual("main", node["page_key"], "a running test blocks its own page only")

    def test_hidden_creative_rewrites_are_rejected(self):
        rewrite = idea(kind="page", creative_fields=["headline"])
        self.refused(rewrite, "hidden_creative_rewrite")
        reminder = idea(kind="reminder", creative_fields=["overlay"])
        self.refused(reminder, "hidden_creative_rewrite")
        combination = shape("combination")
        ad = idea(kind="ad", creative_fields=["headline"], promise_id="promise-1", combination=combination)
        self.refused(ad, "hidden_creative_rewrite", allowed={})
        other = {"headline_from": "creative-2", "text_from": "creative-1", "picture_from": "creative-1"}
        self.refused(dict(ad, combination=other), "hidden_creative_rewrite", allowed={"promise-1": [combination]})
        self.refused(idea(kind="ad", creative_fields=["headline"], promise_id="promise-1"),
                     "hidden_creative_rewrite", allowed={"promise-1": [combination]})
        node, refusal = check_idea(ad, figures=[figure("attendance", 0.8)], allowed={"promise-1": [combination]})
        self.assertIsNone(refusal)
        self.assertEqual("ad", node["kind"], "an ad may use one approved combination of its promise")

    def test_optimising_cheap_clicks_at_the_expense_of_quality_is_rejected(self):
        for target in ("clicks", "ctr", "cpc", "cost_per_click", "impressions"):
            self.refused(idea(target_metric=target), "cheap_clicks_over_quality")
        self.refused(idea(accepts_quality_loss=True), "cheap_clicks_over_quality")
        self.refused(idea(quality_metric=None), "cheap_clicks_over_quality")
        self.refused(idea(quality_metric="registration"), "cheap_clicks_over_quality")
        self.refused(idea(quality_metric="attendance"), "cheap_clicks_over_quality", figures=[])
        self.refused(idea(quality_metric="attendance"), "cheap_clicks_over_quality",
                     figures=[figure("attendance", None)])
        node, refusal = check_idea(idea(quality_metric="attendance"), figures=[figure("attendance", 0.8)])
        self.assertIsNone(refusal)
        self.assertIsNotNone(node)

    def test_a_loss_nobody_feels_or_a_broken_idea_is_refused(self):
        node, refusal = check_idea(idea(affected_per_week=0), figures=[figure("attendance", 0.8)])
        self.assertIsNone(node)
        self.assertEqual("no_meaningful_loss", refusal["code"])
        node, refusal = check_idea(idea(changes=[]))
        self.assertIsNone(node)
        self.assertEqual("invalid_input", refusal["code"])
        node, refusal = check_idea(idea(surprise=1))
        self.assertIsNone(node)
        self.assertEqual("invalid_input", refusal["code"])

    def test_a_refused_idea_stays_in_the_backlog_with_its_reason(self):
        bad = [
            idea(candidate_id="causal", reason="Sign-ups dropped because the form is long."),
            idea(candidate_id="two-edits", changes=["Move the button.", "Shorten the headline."]),
            idea(candidate_id="rewrite", kind="page", creative_fields=["headline"]),
            idea(candidate_id="cheap", target_metric="clicks"),
        ]
        good = idea(candidate_id="good", quality_metric="registrations", page_key=None)
        module, store = ready([*bad, good])
        found = module.next_change("client-a", "run-a")
        self.assertEqual("Move the main button into the first view.", found["body"]["action"])
        kept = {record["body"]["candidate_id"]: record["body"] for record in module.backlog("client-a", "run-a")}
        expected = {"causal": "unsupported_causal_claim", "two-edits": "uncontrolled_simultaneous_edits",
                    "rewrite": "hidden_creative_rewrite", "cheap": "cheap_clicks_over_quality"}
        for candidate_id, code in expected.items():
            self.assertEqual("rejected", kept[candidate_id]["assessment"]["status"], candidate_id)
            self.assertEqual(code, kept[candidate_id]["assessment"]["code"], candidate_id)
            self.assertTrue(kept[candidate_id]["assessment"]["reason"], candidate_id)
        self.assertEqual("selected", kept["good"]["assessment"]["status"])
        self.assertEqual(1, kept["good"]["assessment"]["rank"])


class TestF41Ranking(unittest.TestCase):
    """Safety repairs first; then the earliest meaningful loss; then expected useful outcomes per effort."""

    def test_a_safety_repair_ranks_before_an_optimisation(self):
        repair = idea(candidate_id="repair", step="purchase", repair=True, changes=["Restore the broken checkout link."],
                      affected_per_week=5, recoverable_share=0.1, value_per_outcome=2, effort=4)
        improve = idea(candidate_id="improve", step="start", changes=["Move the button up."],
                       affected_per_week=1000, recoverable_share=0.9, value_per_outcome=50, effort=1)
        found = recommend([improve, repair], figures=[figure("attendance", 0.8)])
        self.assertEqual("repair", found["selected"]["candidate_id"])
        self.assertEqual([1, 2], [row["rank"] for row in found["ranked"]])

    def test_the_earliest_meaningful_loss_wins(self):
        later = idea(candidate_id="later", step="booking", changes=["Simplify the booking step."])
        earlier = idea(candidate_id="earlier", step="start", changes=["Move the button up."])
        found = recommend([later, earlier], figures=[figure("attendance", 0.8)])
        self.assertEqual("earlier", found["selected"]["candidate_id"])
        self.assertEqual(["earlier", "later"], [row["candidate_id"] for row in found["ranked"]])

    def test_expected_useful_outcomes_per_effort_ranks_the_rest(self):
        big = idea(candidate_id="big", affected_per_week=100, recoverable_share=0.2, value_per_outcome=10, effort=2)
        small = idea(candidate_id="small", affected_per_week=200, recoverable_share=0.1, value_per_outcome=10, effort=4)
        found = recommend([small, big], figures=[figure("attendance", 0.8)])
        self.assertEqual("big", found["selected"]["candidate_id"])
        self.assertEqual([100.0, 50.0], [row["score"] for row in found["ranked"]])

    def test_one_recommendation_names_its_group_and_frozen_variables(self):
        first = idea(candidate_id="first", kept_the_same=["the ad", "the form"])
        second = idea(candidate_id="second", step="booking", changes=["Simplify the booking step."], kept_the_same=["the page"])
        module, store = ready([second, first], answers={"figures": [figure("attendance", 0.8)]})
        found = module.next_change("client-a", "run-a")
        self.assertEqual("recommendation", records.check("stored_record", found)["kind"])
        self.assertEqual("run-a:recommendation", found["record_id"])
        body = records.check_shape("recommendation", found["body"])
        self.assertEqual("Move the main button into the first view.", body["action"])
        self.assertEqual("Solo owners", body["affected_group"])
        self.assertEqual(["the ad", "the form"], body["kept_the_same"])
        self.assertEqual("runs/run-a/numbers/week-51.json", body["evidence"])
        assessments = {r["body"]["candidate_id"]: r["body"]["assessment"] for r in module.backlog("client-a", "run-a")}
        self.assertEqual(("selected", 1), (assessments["first"]["status"], assessments["first"]["rank"]))
        self.assertEqual(("queued", 2), (assessments["second"]["status"], assessments["second"]["rank"]))

    def test_the_recommendation_is_kept_once_and_repeat_calls_return_it(self):
        module, store = ready([idea(quality_metric="registrations", page_key=None)])
        first = module.next_change("client-a", "run-a")
        second = module.next_change("client-a", "run-a")
        self.assertEqual(first, second)
        self.assertEqual(1, first["revision"])
        self.assertEqual([first], store.find("client-a", "recommendation", run_id="run-a"))

    def test_nothing_merits_a_test_returns_none(self):
        module, _ = ready()
        self.assertIsNone(module.next_change("client-a", "run-a"))
        rejected, _ = ready([idea(target_metric="clicks")])
        self.assertIsNone(rejected.next_change("client-a", "run-a"))
        self.assertEqual("rejected", rejected.backlog("client-a", "run-a")[0]["body"]["assessment"]["status"])

    def test_a_client_never_sees_another_clients_backlog(self):
        module, store = ready([idea(quality_metric="registrations", page_key=None)])
        self.assertIsNone(module.next_change("client-b", "run-a"))
        self.assertEqual([], module.backlog("client-b", "run-a"))
        with self.assertRaises(NoClient):
            module.next_change("", "run-a")
        with self.assertRaises(NoClient):
            module.next_change(None, "run-a")
        with self.assertRaises(Refusal):
            module.add_idea("client-b", "run-a", idea(candidate_id="other"))
        self.assertEqual([], store.find("client-b", "campaign"))


class TestF41Inputs(unittest.TestCase):
    """F38 metrics, F40 active tests and F17 allowed combinations feed the decision."""

    def test_f38_metrics_supply_the_quality_outcome_and_unknown_is_not_enough(self):
        answers = {"figures": [figure("attendance", 0.8)]}
        ok, _ = ready([idea(candidate_id="ok")], answers=answers)
        self.assertIsNotNone(ok.next_change("client-a", "run-a"))
        self.assertEqual("selected", ok.backlog("client-a", "run-a")[0]["body"]["assessment"]["status"])
        unknown = {"figures": [figure("attendance", None)]}
        refused, _ = ready([idea(candidate_id="unknown")], answers=unknown)
        self.assertIsNone(refused.next_change("client-a", "run-a"))
        assessment = refused.backlog("client-a", "run-a")[0]["body"]["assessment"]
        self.assertEqual(("rejected", "cheap_clicks_over_quality"), (assessment["status"], assessment["code"]))

    def test_f40_a_running_test_holds_only_its_own_page(self):
        module, _ = ready([idea(candidate_id="busy", page_key="solo"), idea(candidate_id="free", page_key="main", step="start")],
                          answers={"figures": [figure("attendance", 0.8)]},
                          experiments=ActiveTests({"solo": example("experiment")}))
        found = module.next_change("client-a", "run-a")
        self.assertEqual("Move the main button into the first view.", found["body"]["action"])
        kept = {r["body"]["candidate_id"]: r["body"]["assessment"] for r in module.backlog("client-a", "run-a")}
        self.assertEqual(("rejected", "uncontrolled_simultaneous_edits"), (kept["busy"]["status"], kept["busy"]["code"]))
        self.assertEqual("selected", kept["free"]["status"])

    def test_f17_allowed_combinations_decide_which_ad_rewrite_is_kept(self):
        combination = shape("combination")
        ad = idea(candidate_id="ad-ok", kind="ad", creative_fields=["headline"], promise_id="promise-1",
                  combination=combination, quality_metric="registrations")
        module, _ = ready([ad], answers={"figures": [figure("registrations", 42)]},
                          creative_mix=Allowed({"promise-1": [combination]}))
        found = module.next_change("client-a", "run-a")
        self.assertEqual("Move the main button into the first view.", found["body"]["action"])
        blocked, _ = ready([ad], answers={"figures": [figure("registrations", 42)]},
                           creative_mix=Allowed({"promise-1": []}))
        self.assertIsNone(blocked.next_change("client-a", "run-a"))
        assessment = blocked.backlog("client-a", "run-a")[0]["body"]["assessment"]
        self.assertEqual("hidden_creative_rewrite", assessment["code"])

    def test_a_different_period_is_passed_to_f38(self):
        period = {"start": "2026-12-07T05:00:00Z", "end": "2026-12-14T05:00:00Z"}
        seen = []

        class Metrics:
            def figures(self, client_id, run_id, asked):
                seen.append((client_id, run_id, asked))
                return [figure("attendance", 0.8)]

        module, _ = ready([idea()], answers={"figures": [figure("attendance", 0.8)]}, period=period)
        module.metrics = Metrics()
        self.assertIsNotNone(module.next_change("client-a", "run-a"))
        self.assertEqual([("client-a", "run-a", period)], seen)


if __name__ == "__main__":
    unittest.main()
