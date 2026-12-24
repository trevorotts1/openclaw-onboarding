"""F10-A1, F10-A2, F10-A3: industry and goal rules (ufa.campaign.playbooks)."""
import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from ufa.core.contracts import contract_tests, records, stand_ins  # noqa: E402
from ufa.core.contracts.interfaces import NoClient, NotAvailable  # noqa: E402
from ufa.campaign.playbooks import (PLAYBOOKS, Playbooks, age_mentions, audience_filter_problems,  # noqa: E402
                                    classify, rules)

ROWS = ("path", "primary_record", "quality_event", "restricted_category", "needs_review")


def fact(name, value, state="confirmed"):
    return {"name": name, "value": value, "source": "https://www.example.com/offer", "state": state}


def offer(name, *values, primary_action="Register", restricted=None, confirmed=True, facts=(), client_id="client-a", run_id="run-a"):
    """A stored_record of the kind `offer` (F06): its body is the frozen `offer` shape."""
    body = {"name": name, "facts": [fact("offer_name", name)] + [fact(f"fact_{i + 1}", value) for i, value in enumerate(values)]
            + list(facts), "primary_action": primary_action, "quality_outcome": None, "terms": None,
            "restricted_category": restricted, "confirmed": confirmed}
    return records.new("stored_record", client_id=client_id, workspace_id="workspace-a", location_id="location-a", run_id=run_id,
                       kind="offer", record_id=f"offer-{run_id}", revision=1, body=body)


class IntakeStandIn(stand_ins.ModuleStandIn):
    """F06's intake as F10 sees it: offer(client_id, run_id) hands back the planted stored record."""

    def __init__(self, offers=(), world="works"):
        super().__init__("intake", world=world)
        self.offers = list(offers)

    def offer(self, client_id, run_id):
        if not isinstance(client_id, str) or not client_id.strip():
            raise NoClient("no client is named")
        if self.world == "no_answer":
            raise NotAvailable("the intake provider did not answer")
        for record in self.offers:
            if (record["client_id"], record["run_id"]) == (client_id, run_id):
                return copy.deepcopy(record)
        return None


def rules_for(record, **more):
    return Playbooks(IntakeStandIn([record], **more)).rules("client-a", "run-a")


class TestPlaybooksInterface(contract_tests.CONTRACT_TESTS["playbooks"], unittest.TestCase):
    """The real module passes the contract test F01 wrote for the `playbooks` interface."""

    def make_ready(self):
        return Playbooks(IntakeStandIn([offer("Evening class", "Outline your book in one evening", primary_action="Register")]))


class TestEachPath(unittest.TestCase):
    """Every one of the six paths gives its own primary record and quality event, through the interface."""

    OFFERS = {
        "author_chapter": offer("Free sample chapter", "Read chapter one of the new book before it is out", primary_action="Send me the chapter"),
        "author_class": offer("Evening class: choose your next goal", "A live class on Thursday with registration on the page", primary_action="Register"),
        "coaching": offer("Business coaching: plan your first workshop", "A discovery call to see if coaching fits", primary_action="Book a call"),
        "workshop": offer("Practice difficult conversations", "A team workshop outline and an inquiry form for employers", primary_action="Request the workshop outline"),
        "property": offer("Request a tour of 12 Elm Street", "Listed home with three bedrooms", primary_action="Request a tour"),
        "generic": offer("Bookkeeping for small shops", "Monthly books and a plain summary", primary_action="Book a call about bookkeeping"),
    }

    def test_each_path_gives_its_primary_record_and_quality_event(self):
        self.assertEqual(set(PLAYBOOKS), set(self.OFFERS))
        for path, record in self.OFFERS.items():
            found = rules_for(record)
            self.assertEqual(path, found["path"], record["body"]["name"])
            self.assertEqual(set(ROWS), set(found))
            self.assertEqual(PLAYBOOKS[path]["primary_record"], found["primary_record"], path)
            self.assertEqual(PLAYBOOKS[path]["quality_event"], found["quality_event"], path)
            self.assertEqual(found, records.check_shape("playbook_rules", found), path)

    def test_each_path_has_a_primary_record_and_a_quality_event_of_its_own(self):
        records_wanted = [book["primary_record"] for book in PLAYBOOKS.values()]
        events = [book["quality_event"] for book in PLAYBOOKS.values()]
        self.assertTrue(all(records_wanted) and all(events))
        self.assertEqual(len(records_wanted), len(set(records_wanted)))
        self.assertEqual(len(events), len(set(events)))
        self.assertFalse(set(records_wanted) & set(events))

    def test_a_plain_service_offer_is_the_generic_path_and_is_kept_for_review(self):
        found = rules_for(self.OFFERS["generic"])
        self.assertEqual(("saved_outcome", "quality_check", None, True), tuple(found[row] for row in ("primary_record", "quality_event", "restricted_category", "needs_review")))
        self.assertTrue(classify(self.OFFERS["generic"])["unknown"])


class TestListedHomeAndAgentTraining(unittest.TestCase):
    """F10-A1: a listed home and agent training are two different playbooks and diverge on housing."""

    HOME = offer("Request a tour of 12 Elm Street", "Listed home with three bedrooms and a garden",
                 "Verified availability for this property", primary_action="Request a tour")
    TRAINING = offer("Real estate agent training: practice difficult conversations",
                     "A team workshop for agents: how to handle the hard client conversations",
                     "An outline of the workshop and an inquiry form for employers", primary_action="Request the workshop outline")

    def test_a_listed_home_is_the_property_playbook_marked_housing_for_review(self):
        found = rules_for(self.HOME)
        self.assertEqual("property", found["path"])
        self.assertEqual(("tour_request", "attended_tour"), (found["primary_record"], found["quality_event"]))
        self.assertEqual("housing", found["restricted_category"])
        self.assertTrue(found["needs_review"], "housing is reviewed before draft routing")

    def test_agent_training_is_the_workshop_playbook_and_not_housing(self):
        found = rules_for(self.TRAINING)
        self.assertEqual("workshop", found["path"], "training for agents is not advertising housing")
        self.assertEqual(("inquiry", "proposal"), (found["primary_record"], found["quality_event"]))
        self.assertIsNone(found["restricted_category"])
        self.assertFalse(found["needs_review"])

    def test_the_two_offers_diverge_in_path_record_event_category_and_review(self):
        home, training = rules_for(self.HOME), rules_for(self.TRAINING)
        for row in ("path", "primary_record", "quality_event", "restricted_category", "needs_review"):
            self.assertNotEqual(home[row], training[row], row)
        self.assertEqual(["property"], classify(self.HOME)["candidates"])
        self.assertEqual(["workshop"], classify(self.TRAINING)["candidates"])

    def test_one_offer_with_both_a_listed_home_and_agent_training_is_not_guessed(self):
        mixed = offer("Agent training: how to win a listing", "A listed home case study for a team workshop")
        found = rules_for(mixed)
        self.assertEqual("generic", found["path"])
        self.assertTrue(found["needs_review"])
        self.assertEqual("housing", found["restricted_category"])
        reading = classify(mixed)
        self.assertTrue(reading["unknown"])
        self.assertEqual(["property", "workshop"], reading["candidates"])


class TestAgeIsUsabilityNotFiltering(unittest.TestCase):
    """F10-A2: usability for people 55+ stays a design goal and never becomes audience filtering."""

    AGED = offer("Evening class for people 55+", "Easy to read for seniors: large-print slides and bigger text",
                 primary_action="Register", restricted=None)

    def test_the_55_plus_offer_gives_a_plain_playbook_rule_with_no_audience_field(self):
        found = rules_for(self.AGED)
        self.assertEqual("author_class", found["path"])
        self.assertEqual(set(ROWS), set(found))
        self.assertEqual([], records.shape_problems("playbook_rules", found))
        self.assertEqual([], audience_filter_problems(found), "the rule itself filters nobody")
        text = " ".join(str(value) for value in found.values()).lower()
        for word in ("55", "senior", "older", "age"):
            self.assertNotIn(word, text)

    def test_the_offer_keeps_its_usability_words_and_they_are_seen_as_design_not_filtering(self):
        mentions = list(age_mentions(self.AGED["body"]))
        self.assertTrue(mentions)
        self.assertTrue(any("55+" in text for _, text in mentions))
        self.assertTrue(any("bigger text" in text for _, text in mentions))

    def test_an_audience_candidate_that_filters_by_age_or_trait_is_flagged(self):
        candidates = (
            {"audience": "people 55+"},
            {"audience": {"age_min": 55}},
            {"age_range": [50, 65]},
            {"gender": "women"},
            {"targeting": {"seniors": True}},
            {"page_note": "Make the text bigger for people 55+."},
            {"rules": {"audience_tag": "solo", "note": "large-print for seniors"}},
            "people 55 and older",
        )
        for candidate in candidates:
            self.assertTrue(audience_filter_problems(candidate), candidate)

    def test_a_candidate_with_no_age_and_no_filter_key_is_not_flagged(self):
        for candidate in ({"page_key": "solo"}, {"note": "Large text and strong contrast."}, ["solo", "creators"],
                          {"offer": "Evening class"}, {"audience_tag": "solo"}):
            self.assertEqual([], audience_filter_problems(candidate), candidate)


class TestUnknownRequiresReview(unittest.TestCase):
    """F10-A3: a classification the offer's words do not settle keeps needs_review true."""

    def test_no_playbook_word_falls_to_generic_and_review(self):
        for name in ("Handmade candles", "Dog grooming for busy owners", "Monthly bookkeeping"):
            record = offer(name, "A local service you can book online", primary_action="Book now")
            found = rules_for(record)
            self.assertEqual(("generic", "saved_outcome", "quality_check", None, True), tuple(found[row] for row in ROWS), name)
            reading = classify(record)
            self.assertTrue(reading["unknown"])
            self.assertEqual([], reading["candidates"], name)
            self.assertEqual([], reading["matched"], name)

    def test_words_of_two_playbooks_are_not_guessed(self):
        record = offer("Free class and a coaching call", "A live class then one to one coaching")
        found = rules_for(record)
        self.assertEqual(("generic", True), (found["path"], found["needs_review"]))
        reading = classify(record)
        self.assertTrue(reading["unknown"])
        self.assertEqual(["author_class", "coaching"], reading["candidates"])
        self.assertEqual([], reading["matched"])
        self.assertIsNone(reading["path"])

    def test_a_path_that_rests_on_an_unconfirmed_fact_is_not_known(self):
        record = offer("Join us Thursday", "Register on the page", facts=[fact("session", "live class", state="unconfirmed")])
        found = rules_for(record)
        self.assertEqual(("generic", True), (found["path"], found["needs_review"]))
        self.assertTrue(classify(record)["unknown"])
        confirmed = offer("Join us Thursday", "Register on the page", facts=[fact("session", "live class", state="confirmed")])
        self.assertEqual(("author_class", False), (rules_for(confirmed)["path"], rules_for(confirmed)["needs_review"]))

    def test_a_restricted_category_is_reviewed_before_draft_routing(self):
        for category in ("housing", "employment", "financial", "other"):
            record = offer("Monthly bookkeeping", restricted=category)
            found = rules_for(record)
            self.assertEqual(category, found["restricted_category"], category)
            self.assertTrue(found["needs_review"], category)
            self.assertEqual("generic", found["path"])
        employment = offer("Career coaching for new graduates", "One to one coaching on job interviews")
        found = rules_for(employment)
        self.assertEqual(("coaching", "employment", True), (found["path"], found["restricted_category"], found["needs_review"]))
        financial = offer("Retirement planning session", "A consultation on retirement income")
        found = rules_for(financial)
        self.assertEqual(("coaching", "financial", True), (found["path"], found["restricted_category"], found["needs_review"]))

    def test_a_known_playbook_without_a_restricted_category_needs_no_review(self):
        for path in ("author_chapter", "author_class", "coaching", "workshop", "property"):
            record = TestEachPath.OFFERS[path]
            if path == "property":
                continue
            found = rules_for(record)
            self.assertEqual((path, None, False), (found["path"], found["restricted_category"], found["needs_review"]), path)

    def test_no_confirmed_offer_is_not_known(self):
        self.assertIsNone(Playbooks(IntakeStandIn([])).rules("client-a", "run-a"))
        self.assertIsNone(rules_for(offer("Evening class", "A live class", confirmed=False)))
        self.assertIsNone(Playbooks(IntakeStandIn([offer("Evening class", "A live class", client_id="client-b")])).rules("client-a", "run-a"))
        with self.assertRaises(NoClient):
            Playbooks(IntakeStandIn([])).rules("", "run-a")
        with self.assertRaises(NoClient):
            Playbooks(IntakeStandIn([])).rules(None, "run-a")
        with self.assertRaises(NotAvailable):
            Playbooks(IntakeStandIn([offer("Evening class", "A live class")], world="no_answer")).rules("client-a", "run-a")

    def test_rules_are_refused_for_an_unconfirmed_offer_and_the_answer_never_filters(self):
        with self.assertRaises(records.ContractError):
            rules(offer("Evening class", "A live class", confirmed=False))
        not_an_offer = records.new("stored_record", client_id="client-a", workspace_id="workspace-a", location_id="location-a",
                                   run_id="run-a", kind="page_plan", record_id="plan-1", revision=1, body={"pages": ["solo"]})
        with self.assertRaises(records.ContractError):
            rules(not_an_offer)
        self.assertEqual([], audience_filter_problems(rules(TestEachPath.OFFERS["author_class"])))


if __name__ == "__main__":
    unittest.main()
