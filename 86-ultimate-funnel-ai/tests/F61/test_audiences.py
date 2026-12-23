"""F61-A1, F61-A3 and F61-A4: audiences proposed from confirmed intake facts, the owner's decision,
no visitor ever worked out, and restricted offers."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import harness as H  # noqa: E402
from ufa.campaign.personas import Personas  # noqa: E402
from ufa.campaign.personas import rules  # noqa: E402
from ufa.core.contracts import records  # noqa: E402
from ufa.core.contracts.interfaces import NoClient, Refusal  # noqa: E402


class TestA1ProposeFromConfirmedFacts(unittest.TestCase):
    def test_audiences_come_only_from_confirmed_facts_each_with_its_reason(self):
        facts = list(H.DEFAULT_FACTS) + [
            H.fact("audience_students", "Students — Study smarter", state="unconfirmed"),
            H.fact("audience_retired", "Retired people — Slow down", state="old"),
            H.fact("audience_unknown", "Someone", state="not_found"),
        ]
        world = H.World(facts=facts)
        proposal = world.personas.propose(H.CLIENT, H.RUN, request="three pages, different angles and audiences")
        self.assertEqual("audience_set", proposal["kind"])
        self.assertEqual("proposed", proposal["body"]["status"])
        tags = [a["tag"] for a in proposal["body"]["audiences"]]
        self.assertEqual(["solo", "contracts", "creators"], tags)
        self.assertNotIn("students", tags)
        self.assertNotIn("retired", tags)
        confirmed_names = {f["name"] for f in facts if f["state"] == "confirmed"}
        for audience in proposal["body"]["audiences"]:
            self.assertTrue(audience["reason"])
            self.assertLessEqual(len(audience["reason"]), 300)
            self.assertTrue(audience["sources"])
            for source in audience["sources"]:
                self.assertIn(source["fact"], confirmed_names)
                self.assertEqual("workforce interview", source["source"])
        solo = proposal["body"]["audiences"][0]
        self.assertEqual(("Solo founders", "Stop being the whole company"), (solo["name"], solo["angle"]))
        self.assertEqual("For Solo founders.", solo["for_whom"])
        records.check("stored_record", proposal)

    def test_an_unconfirmed_offer_is_refused_and_nothing_is_stored(self):
        world = H.World(offer_confirmed=False)
        with self.assertRaises(Refusal):
            world.personas.propose(H.CLIENT, H.RUN)
        self.assertIsNone(world.personas.audience_set(H.CLIENT, H.RUN))
        self.assertEqual([], world.skill71.calls)
        self.assertEqual([], world.experiments.calls)
        self.assertEqual([], world.routes.calls)

    def test_only_unconfirmed_audience_facts_gives_no_proposal(self):
        facts = [H.fact("offer_name", "Evening class"),
                 H.fact("audience_profile", "Solo founders, creators", state="unconfirmed")]
        world = H.World(facts=facts)
        with self.assertRaises(Refusal):
            world.personas.propose(H.CLIENT, H.RUN)
        self.assertIsNone(world.personas.audience_set(H.CLIENT, H.RUN))

    def test_profile_text_is_split_into_a_small_set(self):
        facts = [H.fact("offer_name", "Evening class"),
                 H.fact("audience_profile", "Solo founders, people chasing contracts; creators")]
        world = H.World(facts=facts)
        proposal = world.personas.propose(H.CLIENT, H.RUN)
        tags = [a["tag"] for a in proposal["body"]["audiences"]]
        self.assertEqual(["solo-founders", "people-chasing-contracts", "creators"], tags)
        self.assertEqual("The confirmed audience profile names Solo founders (from workforce interview).",
                         proposal["body"]["audiences"][0]["reason"])

    def test_plain_audience_names_get_their_own_name_as_the_angle(self):
        facts = [H.fact("offer_name", "Evening class"),
                 H.fact("audience_profile", "Solo founders, creators"),
                 H.fact("audience_bidders", "Contract bidders")]
        world = H.World(facts=facts)
        proposal, confirmed = world.propose_and_confirm()
        for record in (proposal, confirmed):
            for audience in record["body"]["audiences"]:
                self.assertEqual(audience["name"], audience["angle"])
        bidders = next(a for a in confirmed["body"]["audiences"] if a["tag"] == "bidders")
        self.assertEqual("Contract bidders", bidders["angle"])
        plan = world.build()["body"]
        for audience in plan["audiences"]:
            self.assertEqual(audience["name"], audience["angle"])
            self.assertNotEqual("None", audience["angle"])
            self.assertEqual(f"visit:{audience['tag']}:{rules.slug_angle(audience['name'])}",
                             audience["visit_reference"]["value"])
            self.assertIn(audience["angle"], audience["page_revisions"]["B"]["version_b"]["reason"])

    def test_more_than_six_are_cut_to_a_small_set_and_the_rest_named(self):
        groups = "Growers, Builders, Sellers, Coaches, Writers, Makers, Founders, Bidders"
        world = H.World(facts=[H.fact("offer_name", "Evening class"), H.fact("audience_profile", groups)])
        proposal = world.personas.propose(H.CLIENT, H.RUN)
        self.assertEqual(6, len(proposal["body"]["audiences"]))
        self.assertEqual(2, len(proposal["body"]["left_out"]))
        self.assertIn("small set", proposal["body"]["left_out"][0]["why"])

    def test_nothing_is_planned_or_built_until_the_owner_confirms(self):
        world = H.World()
        world.personas.propose(H.CLIENT, H.RUN)
        for nothing in (world.skill71.calls, world.experiments.calls, world.routes.calls):
            self.assertEqual([], nothing)
        with self.assertRaises(Refusal):
            world.build()
        self.assertIsNone(world.personas.plan(H.CLIENT, H.RUN))
        self.assertEqual([], world.revisions())
        self.assertEqual([], world.experiments_stored())
        self.assertEqual([], world.skill71.calls)
        self.assertEqual([], world.routes.calls)
        self.assertEqual([], world.experiments.calls)

    def test_without_a_proposal_build_is_refused(self):
        world = H.World()
        with self.assertRaises(Refusal):
            world.build()
        self.assertEqual([], world.skill71.calls)

    def test_owner_keeps_changes_and_drops_each_audience(self):
        world = H.World()
        proposal, confirmed = world.propose_and_confirm([
            {"tag": "solo", "decision": "keep"},
            {"tag": "contracts", "decision": "change", "new_tag": "bidders", "name": "Contract bidders",
             "angle": "Win the contract", "button": "I bid on contracts"},
            {"tag": "creators", "decision": "drop"},
        ])
        self.assertEqual("confirmed", confirmed["body"]["status"])
        self.assertEqual(2, confirmed["revision"])
        self.assertTrue(confirmed["body"]["confirmed_at"])
        self.assertEqual(["creators"], confirmed["body"]["dropped"])
        self.assertEqual(["contracts"], confirmed["body"]["changed"])
        kept = confirmed["body"]["audiences"]
        self.assertEqual(["solo", "bidders"], [a["tag"] for a in kept])
        self.assertEqual("Contract bidders", kept[1]["name"])
        self.assertEqual("Win the contract", kept[1]["angle"])
        self.assertEqual("I bid on contracts", kept[1]["button"])
        self.assertEqual("For Contract bidders.", kept[1]["for_whom"])
        plan = world.build()
        tags = [a["tag"] for a in plan["body"]["audiences"]]
        self.assertEqual(["solo", "bidders"], tags)
        self.assertNotIn("creators", [a["tag"] for a in plan["body"]["audiences"]])
        destination = world.store.get(H.CLIENT, "destination", plan["body"]["destination"]["destination_id"])
        self.assertEqual(["solo", "bidders"], destination["approved_tags"])
        self.assertEqual(["main", "solo", "bidders"], [p["page_key"] for p in destination["pages"]])

    def test_every_proposed_audience_needs_one_valid_decision(self):
        world = H.World()
        world.personas.propose(H.CLIENT, H.RUN)
        bad_sets = [
            ([{"tag": "solo", "decision": "keep"}], "not decided"),
            ([{"tag": "solo", "decision": "keep"}, {"tag": "contracts", "decision": "keep"},
              {"tag": "creators", "decision": "keep"}, {"tag": "nobody", "decision": "keep"}], "not a proposed"),
            ([{"tag": "solo", "decision": "keep"}, {"tag": "solo", "decision": "drop"},
              {"tag": "contracts", "decision": "keep"}, {"tag": "creators", "decision": "keep"}], "twice"),
            ([{"tag": "solo", "decision": "keep"}, {"tag": "contracts", "decision": "keep"},
              {"tag": "creators", "decision": "drop"}, {"tag": "creators", "decision": "drop"}], "twice"),
            ([{"tag": "solo", "decision": "drop"}, {"tag": "contracts", "decision": "drop"},
              {"tag": "creators", "decision": "drop"}], "keep at least one"),
            ([{"tag": "solo", "decision": "keep", "name": "Other"}, {"tag": "contracts", "decision": "keep"},
              {"tag": "creators", "decision": "keep"}], "unchanged"),
            ([{"tag": "solo", "decision": "drop", "button": "x"}, {"tag": "contracts", "decision": "keep"},
              {"tag": "creators", "decision": "keep"}], "no changes"),
            ([{"tag": "solo", "decision": "change"}, {"tag": "contracts", "decision": "keep"},
              {"tag": "creators", "decision": "keep"}], "names at least one"),
            ([{"tag": "solo", "decision": "keep", "age_min": 25}, {"tag": "contracts", "decision": "keep"},
              {"tag": "creators", "decision": "keep"}], "does not take"),
            ([{"tag": "solo", "decision": "sometimes"}, {"tag": "contracts", "decision": "keep"},
              {"tag": "creators", "decision": "keep"}], "keep, change or drop"),
        ]
        for decisions, words in bad_sets:
            with self.subTest(words=words):
                with self.assertRaises(Refusal) as caught:
                    world.personas.decide(H.CLIENT, H.RUN, decisions, principal=H.OWNER)
                self.assertIn(words, str(caught.exception))
        stored = world.personas.audience_set(H.CLIENT, H.RUN)
        self.assertEqual(("proposed", 1), (stored["body"]["status"], stored["revision"]))
        self.assertEqual([], world.skill71.calls)

    def test_only_the_owner_decides_and_the_decision_names_them(self):
        world = H.World()
        world.personas.propose(H.CLIENT, H.RUN)
        keep = [{"tag": t, "decision": "keep"} for t in ("solo", "contracts", "creators")]
        for principal in (None, {}, {"kind": "agent", "id": "agent-1"}, {"kind": "engine", "id": "ufa.personas"},
                          {"kind": "owner", "id": ""}):
            with self.subTest(principal=principal):
                with self.assertRaises(Refusal) as caught:
                    world.personas.decide(H.CLIENT, H.RUN, keep, principal=principal)
                self.assertIn("only the owner", str(caught.exception))
        self.assertEqual("proposed", world.personas.audience_set(H.CLIENT, H.RUN)["body"]["status"])
        confirmed = world.personas.decide(H.CLIENT, H.RUN, keep, principal=H.OWNER)
        self.assertEqual(H.OWNER, confirmed["body"]["confirmed_by"])

    def test_a_repeat_decision_returns_the_same_record_and_a_change_is_refused(self):
        world = H.World()
        proposal, confirmed = world.propose_and_confirm()
        again = world.personas.decide(H.CLIENT, H.RUN, [{"tag": t, "decision": "keep"} for t in ("solo", "contracts", "creators")], principal=H.OWNER)
        self.assertEqual(confirmed, again)
        self.assertEqual(confirmed, world.personas.decide(
            H.CLIENT, H.RUN, [{"tag": t, "decision": "keep"} for t in ("creators", "solo", "contracts")], principal=H.OWNER))
        with self.assertRaises(Refusal):
            world.personas.decide(H.CLIENT, H.RUN, [{"tag": "solo", "decision": "drop"},
                                                    {"tag": "contracts", "decision": "keep"},
                                                    {"tag": "creators", "decision": "keep"}], principal=H.OWNER)
        self.assertEqual(confirmed, world.personas.audience_set(H.CLIENT, H.RUN))
        self.assertEqual([confirmed], world.store.find(H.CLIENT, "audience_set", run_id=H.RUN))

    def test_a_blank_client_is_refused_on_every_call(self):
        world = H.World()
        for call in (lambda: world.personas.propose("", H.RUN),
                     lambda: world.personas.decide("  ", H.RUN, [], principal=H.OWNER),
                     lambda: world.personas.build_plan("", H.RUN, promise_id=H.PROMISE, binding_id=H.BINDING),
                     lambda: world.personas.plan("", H.RUN),
                     lambda: world.personas.verify_plan("", H.RUN, {})):
            with self.assertRaises(NoClient):
                call()

    def test_one_client_never_reads_or_writes_another(self):
        a, b = H.World(), H.World(client_id="client-b")
        a.propose_and_confirm()
        b_proposal = b.personas.propose("client-b", H.RUN)
        self.assertEqual(["solo", "contracts", "creators"], [x["tag"] for x in b_proposal["body"]["audiences"]])
        self.assertIsNone(b.personas.audience_set(H.CLIENT, H.RUN))
        self.assertIsNone(a.personas.audience_set("client-b", H.RUN))
        a_plan = a.build()
        self.assertEqual([], b.experiments_stored())
        self.assertEqual([], b.revisions())
        self.assertEqual([a_plan["record_id"]], [p["record_id"] for p in a.store.find(H.CLIENT, "page_plan", run_id=H.RUN)])
        self.assertEqual([], a.store.find("client-b", "page_plan", run_id=H.RUN))


class TestA3NoVisitorAndCopyGuard(unittest.TestCase):
    def test_page_words_say_who_it_is_for_never_what_a_visitor_is(self):
        world = H.World(facts=[
            H.fact("offer_name", "Evening class"),
            H.fact("audience_solo", "Solo founders — Stop being the whole company."),
            H.fact("audience_community", "Black women who build — Build it together."),
        ])
        proposal, confirmed = world.propose_and_confirm([
            {"tag": "solo", "decision": "keep"}, {"tag": "community", "decision": "keep"}])
        for audience in confirmed["body"]["audiences"]:
            self.assertTrue(audience["for_whom"].startswith("For "))
            self.assertEqual(f"For {audience['name']}.", audience["for_whom"])
        plan = world.build()
        text = records.canonical(plan["body"])
        for audience in plan["body"]["audiences"]:
            self.assertTrue(audience["for_whom"].startswith("For "))
            for phrase in ("you are", "You are", "we know", "we detected"):
                self.assertNotIn(phrase, audience["for_whom"] + " " + audience["button"] + " " + audience["angle"])

    def test_words_that_tell_a_visitor_what_they_are_are_refused(self):
        world = H.World(facts=[
            H.fact("offer_name", "Evening class"),
            H.fact("audience_profile", "You are a busy mom, We know you are a solo founder")])
        with self.assertRaises(Refusal) as caught:
            world.personas.propose(H.CLIENT, H.RUN)
        self.assertIn("never tells a visitor what they are", str(caught.exception))
        self.assertIsNone(world.personas.audience_set(H.CLIENT, H.RUN))
        world2 = H.World()
        world2.personas.propose(H.CLIENT, H.RUN)
        for change in ({"button": "We know you are a creator"}, {"angle": "You look like a solo founder"},
                       {"name": "You appear to be a bidder"}):
            decision = {"tag": "solo", "decision": "change", **change}
            with self.subTest(change=change):
                with self.assertRaises(Refusal):
                    world2.personas.decide(H.CLIENT, H.RUN, [decision, {"tag": "contracts", "decision": "keep"},
                                                             {"tag": "creators", "decision": "keep"}],
                                           principal=H.OWNER)
        self.assertEqual("proposed", world2.personas.audience_set(H.CLIENT, H.RUN)["body"]["status"])

    def test_every_audience_traces_to_a_confirmed_intake_fact(self):
        world = H.World()
        _, confirmed = world.propose_and_confirm()
        confirmed_names = {f["name"] for f in world.offer["body"]["facts"] if f["state"] == "confirmed"}
        for audience in confirmed["body"]["audiences"]:
            self.assertTrue(audience["sources"])
            self.assertTrue(all(s["fact"] in confirmed_names for s in audience["sources"]))
            self.assertTrue(all(f["state"] == "confirmed" for f in world.offer["body"]["facts"]
                                if f["name"] in {s["fact"] for s in audience["sources"]}))

    def test_no_call_takes_a_visitor_a_click_or_a_device(self):
        import inspect
        for method in (Personas.propose, Personas.decide, Personas.build_plan):
            names = set(inspect.signature(method).parameters)
            for banned in ("visit", "visitor", "click", "cookie", "device", "fingerprint", "ip", "age", "gender"):
                self.assertNotIn(banned, names, method.__name__)
        world = H.World()
        _, confirmed = world.propose_and_confirm()
        allowed = {"tag", "name", "angle", "button", "for_whom", "reason", "sources"}
        for audience in confirmed["body"]["audiences"]:
            self.assertLessEqual(set(audience), allowed)


class TestA4RestrictedCategory(unittest.TestCase):
    def test_housing_employment_and_financial_get_no_age_or_gender_split_and_say_why(self):
        for category in ("housing", "employment", "financial"):
            with self.subTest(category=category):
                world = H.World(restricted_category=category)
                world.propose_and_confirm()
                plan = world.build()
                restricted = plan["body"]["restricted_offer"]
                self.assertTrue(restricted["marked"])
                self.assertEqual(category, restricted["category"])
                self.assertFalse(restricted["age_gender_split"])
                self.assertIn("no age or gender split", restricted["why"])
                self.assertIn(category, restricted["why"])
                destination = world.store.get(H.CLIENT, "destination", plan["body"]["destination"]["destination_id"])
                for page in destination["pages"]:
                    self.assertLessEqual(set(page["rules"]), {"audience_tag"})
                for link in plan["body"]["tagged_links"]:
                    self.assertNotIn("age", link["address"])
                    self.assertNotIn("gender", link["address"])

    def test_a_plain_offer_has_no_restricted_mark_and_no_split_anywhere(self):
        world = H.World()
        world.propose_and_confirm()
        plan = world.build()
        restricted = plan["body"]["restricted_offer"]
        self.assertEqual({"marked": False, "category": None, "age_gender_split": False, "why": None}, restricted)
        destination = world.store.get(H.CLIENT, "destination", plan["body"]["destination"]["destination_id"])
        self.assertTrue(all(set(p["rules"]) <= {"audience_tag"} for p in destination["pages"]))

    def test_a_restricted_offer_refuses_an_age_or_gender_audience(self):
        facts = [H.fact("offer_name", "Mortgage review"),
                 H.fact("audience_profile", "Women buyers — Get pre-approved, First-time buyers — Start here")]
        world = H.World(facts=facts, restricted_category="financial")
        with self.assertRaises(Refusal) as caught:
            world.personas.propose(H.CLIENT, H.RUN)
        self.assertIn("no age or gender split", str(caught.exception))
        self.assertIsNone(world.personas.audience_set(H.CLIENT, H.RUN))

        world2 = H.World(restricted_category="employment")
        world2.personas.propose(H.CLIENT, H.RUN)
        with self.assertRaises(Refusal) as caught:
            world2.personas.decide(H.CLIENT, H.RUN, [
                {"tag": "solo", "decision": "change", "name": "Men under 40"},
                {"tag": "contracts", "decision": "keep"}, {"tag": "creators", "decision": "keep"}], principal=H.OWNER)
        self.assertIn("no age or gender split", str(caught.exception))

    def test_a_confirmed_fact_named_with_a_protected_tag_is_refused_at_propose(self):
        for name, value in (("audience_women", "Buyers"), ("audience_under_40", "Young buyers")):
            with self.subTest(name=name):
                facts = [H.fact("offer_name", "Mortgage review"), H.fact(name, value)]
                world = H.World(facts=facts, restricted_category="financial")
                with self.assertRaises(Refusal) as caught:
                    world.personas.propose(H.CLIENT, H.RUN)
                self.assertIn("no age or gender split", str(caught.exception))
                self.assertIsNone(world.personas.audience_set(H.CLIENT, H.RUN))

    def test_an_owner_change_of_new_tag_alone_is_refused_at_decide(self):
        for new_tag in ("women", "moms", "under-40"):
            with self.subTest(new_tag=new_tag):
                world = H.World(restricted_category="employment")
                world.personas.propose(H.CLIENT, H.RUN)
                with self.assertRaises(Refusal) as caught:
                    world.personas.decide(H.CLIENT, H.RUN, [
                        {"tag": "solo", "decision": "change", "new_tag": new_tag},
                        {"tag": "contracts", "decision": "keep"}, {"tag": "creators", "decision": "keep"}],
                        principal=H.OWNER)
                self.assertIn("no age or gender split", str(caught.exception))
                self.assertEqual("proposed", world.personas.audience_set(H.CLIENT, H.RUN)["body"]["status"])
                self.assertEqual([], world.skill71.calls)

    def test_a_planted_restricted_confirmed_set_is_refused_before_anything_is_built(self):
        for planted in (
                {"tag": "moms", "name": "Moms aged 30-45", "angle": "Buy a home", "button": "Moms aged 30-45",
                 "for_whom": "For Moms aged 30-45.", "reason": "planted for the test", "sources": []},
                {"tag": "women", "name": "Buyers", "angle": "Buy a home", "button": "Buyers",
                 "for_whom": "For Buyers.", "reason": "planted for the test", "sources": []},
                {"tag": "under-40", "name": "Buyers", "angle": "Buy a home", "button": "Buyers",
                 "for_whom": "For Buyers.", "reason": "planted for the test", "sources": []}):
            with self.subTest(tag=planted["tag"]):
                world = H.World(restricted_category="housing")
                world.store.put("audience_set", records.new(
                    "stored_record", client_id=H.CLIENT, workspace_id=H.WORKSPACE, location_id=H.LOCATION,
                    run_id=H.RUN, kind="audience_set", record_id=world.personas._set_id(H.RUN), revision=1,
                    body={"schema_version": "1.0", "status": "confirmed", "request": None, "audiences": [planted],
                          "dropped": [], "left_out": [], "restricted_category": "housing", "proposed_at": H.NOW,
                          "confirmed_at": H.NOW}))
                with self.assertRaises(Refusal) as caught:
                    world.build()
                self.assertIn("no age or gender split", str(caught.exception))
                self.assertEqual([], world.skill71.calls)
                self.assertEqual([], world.routes.calls)
                self.assertEqual([], world.experiments.calls)
                self.assertIsNone(world.personas.plan(H.CLIENT, H.RUN))

    def test_the_playbook_rules_can_mark_the_offer_restricted(self):
        world = H.World(playbook_rules=H.shape("playbook_rules", path="coaching", primary_record="inquiry",
                                               quality_event="proposal", restricted_category="employment",
                                               needs_review=True))
        world.propose_and_confirm()
        plan = world.build()
        self.assertEqual("employment", plan["body"]["restricted_offer"]["category"])
        self.assertTrue(plan["body"]["restricted_offer"]["marked"])
        self.assertIn("no age or gender split", plan["body"]["restricted_offer"]["why"])


if __name__ == "__main__":
    unittest.main()
