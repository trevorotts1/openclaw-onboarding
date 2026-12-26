"""F60FU3: what only the owner may decide, asked for by the agent. The agent never says yes for the owner, and one yes
is for its own words, campaign and version, once. The engine and its F53 adapter are real; Command Center's inbox is played."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from world import ANSWERS, CLIENT, RUN, SCOPE, SENTENCE, World  # noqa: E402

from ufa.adapters.skill71 import writing  # noqa: E402
from ufa.campaign.commands import recall  # noqa: E402
from ufa.campaign.commands.own_actions import quoted  # noqa: E402
from ufa.core.contracts import records  # noqa: E402

AGENT = {"kind": "agent", "id": "run-script"}
NAME = {"name": "offer_name", "value": "The room where owners grow"}
TERMS = {"name": "terms", "value": (
    "The class is free and there is no card needed to register. The program is $1,500, or three payments of $550. You can cancel in the first "
    "14 days and get your money back, as long as you came to the first two calls. After that there are no refunds, but you can move to a later "
    "group one time. Seats are for one person and cannot be shared.")}


class TestOwnerDoor(World):
    def setUp(self):
        super().setUp()
        self.ask("campaign.start", {"goal": SENTENCE}, principal=AGENT)
        self.ask("offer.read_profile", principal=AGENT)

    def send(self, action, inputs, *yes, state="done", **more):
        return self.ask(action, inputs, state=state, principal=AGENT, approval_refs=yes, **more)

    def waits(self, action, inputs, **more):
        return self.send(action, inputs, state="waiting_on_owner", **more)["details"]

    def refused(self, action, inputs, *yes, **more):
        """Refused, and not one record of the offer, the audiences, the recipes or the used yeses is different."""
        def kept():
            return [self.store.find(CLIENT, kind) for kind in ("offer", "audience_set", "recipe", "owner_word")]
        before = kept()
        said = self.send(action, inputs, *yes, state="refused", **more)
        self.assertEqual(before, kept())
        return said["message"]

    def yes(self, action, inputs, **more):
        """The agent asks, and the owner says yes in chat: the approval id."""
        approval_id = self.waits(action, inputs, **more)["approval_id"]
        self.host.inbox.owner_decides(approval_id, via="chat")
        return approval_id

    def offer(self):
        return self.engine.intake.offer(CLIENT, RUN)

    def fact(self, name):
        return [f["value"] for f in self.offer()["body"]["facts"] if f["name"] == name and f["state"] == "confirmed"]

    # ---- the way through ------------------------------------------------------------------------------------------
    def test_the_agent_asks_the_owner_says_yes_and_the_same_command_is_done_once(self):
        before = self.offer()
        asked = self.waits("offer.answer", NAME)
        self.assertEqual('The offer\'s offer_name is "The room where owners grow"', asked["plan"])
        self.assertEqual(before, self.offer(), "asking saves nothing")
        shown = self.host.inbox.requests[asked["approval_id"]]
        self.assertIn(f"Plan: {asked['plan']}\n", shown["summary"], "the owner reads the exact words")
        self.assertEqual(asked["approval_id"], self.waits("offer.answer", NAME)["approval_id"], "asked twice is one request to the owner")
        self.assertIn("pending", self.refused("offer.answer", NAME, asked["approval_id"]))

        self.host.inbox.owner_decides(asked["approval_id"], via="chat")
        self.assertEqual("primary_action", self.send("offer.answer", NAME, asked["approval_id"])["details"]["next_question"]["name"])
        self.assertEqual([NAME["value"]], self.fact("offer_name"))
        [used] = self.store.find(CLIENT, "owner_word")
        giver = self.engine.approvals.read(CLIENT, asked["approval_id"])["decided_by"]
        self.assertEqual(("owner", giver, asked["plan"]), (giver["kind"], used["body"]["given_by"], used["body"]["words"]))
        self.refused("offer.answer", NAME, asked["approval_id"])
        self.assertEqual([], self.ask("campaign.stop")["details"]["to_reconcile"], "an answered question is not left open")

    def test_several_answers_take_one_yes_to_all_their_words(self):
        several = {"answers": [{"name": "price", "value": "$97"}, {"name": "terms", "value": "Pay once."}]}
        asked = self.waits("offer.answer", several)
        for words in ('price: "$97"', 'terms: "Pay once."'):
            self.assertIn(words, asked["plan"])
        self.host.inbox.owner_decides(asked["approval_id"], via="chat")
        left = self.engine.dispatcher._inputs_of_a_yes(CLIENT, RUN, self.engine.approvals.read(CLIENT, asked["approval_id"])["request"])[1]
        self.assertIn("answers", left, "a yes to words carries nothing out by itself: the agent sends them again")
        self.refused("offer.answer", {"answers": several["answers"][:1]}, asked["approval_id"])
        self.send("offer.answer", several, asked["approval_id"])
        self.assertEqual((["$97"], ["Pay once."]), (self.fact("price"), self.fact("terms")))
        for wrong in ({}, {**several, "name": "price"}, {**several, "value": "$1"}):
            self.assertIn("give either one name", self.refused("offer.answer", wrong))

    def test_pictures_sent_in_two_answers_are_all_kept_and_the_owner_reads_it(self):
        def five(start):
            return "\n".join(f"https://storage.googleapis.com/msgsndr/location-a/media/{n}.png Picture {n}" for n in range(start, start + 5))

        for inputs, note in (({"answers": [{"name": "page_pictures", "value": five(0)}]}, ""),
                             ({"answers": [{"name": "page_pictures", "value": five(5)}]}, " (added to the 5 sent before)"),
                             ({"name": "page_pictures", "value": five(8)}, " (added to the 10 sent before)")):
            asked = self.waits("offer.answer", inputs)
            self.assertTrue(asked["plan"].endswith('"' + note), asked["plan"])
            self.host.inbox.owner_decides(asked["approval_id"], via="chat")
            self.send("offer.answer", inputs, asked["approval_id"])
        [kept] = self.fact("page_pictures")
        self.assertEqual([f"Picture {n}" for n in range(13)], [line.split(" ", 1)[1] for line in kept.splitlines()])

    def test_the_owner_reads_what_the_sign_up_form_will_ask_before_the_yes(self):
        asked = self.waits("offer.answer", {"answers": [{"name": "form_fields", "value": "name and email only"}]})
        self.assertIn("the form asks for first name, last name and email address, nothing else, and says: By sending this form you agree that we may "
                      "contact you by email.", asked["plan"])
        self.assertIn("Name only what it should ask for", self.refused("offer.answer", {"name": "form_fields", "value": "name and email, no phone"}))

    def test_none_clears_an_optional_answer_and_a_needed_one_stays_required(self):
        self.ask("offer.answer", {"name": "founder_story", "value": "A story only the owner tells."})
        self.assertEqual(["A story only the owner tells."], self.fact("founder_story"))
        before = self.offer()["revision"]
        self.ask("offer.answer", {"name": "founder_story", "value": "none"})
        self.assertEqual([], self.fact("founder_story"))
        self.assertEqual(before + 1, self.offer()["revision"], "a clear is a versioned save like any answer")
        self.assertNotIn("founder_story", writing.answers(self.offer()["body"]))
        self.ask("offer.answer", {"answers": [{"name": "promise", "value": "I promise this."},
                                              {"name": "proof", "value": "A client said it worked."}]})
        self.ask("offer.answer", {"answers": [{"name": "promise", "value": "None"},
                                              {"name": "voice", "value": "plain and warm"}]})
        self.assertEqual(([], ["plain and warm"]), (self.fact("promise"), self.fact("voice")))
        self.ask("offer.answer", {"name": "audience", "value": "Owners with a steady week."})
        said = self.ask("offer.answer", {"name": "audience", "value": "none"}, state="refused")
        self.assertIn("cannot be cleared", said["message"])
        self.assertEqual(["Owners with a steady week."], self.fact("audience"))
        self.assertIn("cannot be cleared", self.refused("offer.answer", {"name": "price", "value": "none"}))
        self.assertIn("cannot be cleared", self.refused("offer.answer", {"name": "offer_name", "value": "none"}))
        self.assertEqual([], self.fact("offer_name"), "the needed offer name is still open")
        self.ask("offer.answer", {"name": "terms", "value": "none"})
        self.assertEqual(["none"], self.fact("terms"), "terms keeps its own say none")

    def test_a_cleared_form_answer_is_shown_before_the_yes_and_leaves_the_accounts_form_alone(self):
        self.ask("offer.answer", {"name": "form_fields", "value": "name and email"})
        self.assertEqual(["name and email"], self.fact("form_fields"))
        said = self.ask("offer.answer", {"name": "form_fields", "value": "name and email, no phone"}, state="refused")
        self.assertIn("Name only what it should ask for", said["message"])
        asked = self.waits("offer.answer", {"name": "form_fields", "value": "none"})
        self.assertIn('The offer\'s form_fields is "none"', asked["plan"])
        self.assertIn("clears your answer to form fields", asked["plan"])
        self.assertIn("Convert & Flow is left as it is", asked["plan"])
        self.host.inbox.owner_decides(asked["approval_id"], via="chat")
        self.send("offer.answer", {"name": "form_fields", "value": "none"}, asked["approval_id"])
        self.assertEqual([], self.fact("form_fields"))
        self.assertNotIn("form_fields", writing.answers(self.offer()["body"]))

    def test_what_was_found_is_confirmed_as_it_stands(self):
        self.ask("offer.answer", NAME)
        facts = [{**f, "state": "unconfirmed"} if f["name"] == "business_name" else f for f in self.offer()["body"]["facts"]]
        self.engine.intake._save(CLIENT, RUN, facts)
        found = {"name": "business_name"}
        asked = self.waits("offer.answer", found)
        self.assertRegex(asked["plan"], r'^The offer\'s business_name is "Example Company" \(from ".+"\)$')
        self.host.inbox.owner_decides(asked["approval_id"])
        self.send("offer.answer", found, asked["approval_id"])
        self.assertEqual(["Example Company"], self.fact("business_name"))
        self.assertIn("nothing was found", self.refused("offer.answer", {"name": "price"}))

    def test_the_audiences_are_the_owners_and_the_owner_is_kept_as_the_giver(self):
        self.start_answers()
        shown = self.send("audiences.propose", {"request": SENTENCE})["details"]["audiences"]
        first, *others = [a["tag"] for a in shown]
        decisions = {"decisions": [{"tag": first, "decision": "change", "new_tag": "solo"}, *({"tag": tag, "decision": "keep"} for tag in others)]}
        self.assertIn("for each proposed audience", self.refused("audiences.decide", {"decisions": decisions["decisions"][:1]}))
        yes = self.yes("audiences.decide", decisions)
        dropped = {"decisions": [{"tag": first, "decision": "keep"}, *({"tag": tag, "decision": "drop"} for tag in others)]}
        self.assertIn("other words", self.refused("audiences.decide", dropped, yes))
        self.send("audiences.decide", decisions, yes)
        kept = self.engine.personas.audience_set(CLIENT, RUN)["body"]
        self.assertEqual(("confirmed", "solo"), (kept["status"], kept["audiences"][0]["tag"]))
        self.assertEqual(self.engine.approvals.read(CLIENT, yes)["decided_by"], kept["confirmed_by"])
        self.refused("audiences.decide", decisions, yes)

    def start_answers(self):
        """The offer confirmed by the owner's own commands, the way the example walk does it."""
        for name, value in ANSWERS.items():
            after = self.ask("offer.answer", {"name": name, "value": value})["details"]
        while after["next_question"]:
            after = self.ask("offer.answer", {"name": after["next_question"]["name"]})["details"]

    def test_a_way_of_working_is_kept_on_the_owners_yes_and_that_yes_is_used_once(self):
        named = {"request_key": "request-a"}
        self.assertIn("same way twice", self.refused("recipe.keep", named))
        saved = {"action": "page.build", "inputs": {"page_kind": "sales"}}
        for key in ("request-a", "request-b"):
            recall.remember(self.store, self.command("campaign.go", request_key=key), saved)
        asked = self.waits("recipe.keep", named)
        self.assertEqual('Keep this way of doing page.build for next time: {"page_kind":"sales"}', asked["plan"])
        self.assertEqual([], self.store.find(CLIENT, "recipe"))
        self.host.inbox.owner_decides(asked["approval_id"])
        kept = self.send("recipe.keep", named, asked["approval_id"])["details"]["recipe_id"]
        self.assertEqual([kept], [one["record_id"] for one in self.store.find(CLIENT, "recipe")])
        self.assertIn("used already", self.refused("recipe.keep", named, asked["approval_id"]))

    # ---- what no yes opens ------------------------------------------------------------------------------------------
    def test_a_yes_for_other_words_another_action_or_an_older_offer_is_refused(self):
        yes = self.yes("offer.answer", NAME)
        self.assertIn("other words", self.refused("offer.answer", {**NAME, "value": "Another name"}, yes))
        self.assertIn("other words", self.refused("offer.answer", {**NAME, "name": "terms"}, yes))
        self.assertIn("another action", self.refused_audiences(yes))
        self.ask("offer.answer", {"name": "terms", "value": "Free to join."})
        self.assertIn("another version", self.refused("offer.answer", NAME, yes))

    def refused_audiences(self, yes):
        """The audiences are proposed straight into the store, so the offer stays at the version the yes is for."""
        self.store.put("audience_set", records.new("stored_record", **SCOPE, kind="audience_set", record_id=self.engine.personas._set_id(RUN),
                                                   revision=1, body={"status": "proposed", "audiences": [{"tag": "solo"}]}))
        return self.refused("audiences.decide", {"decisions": [{"tag": "solo", "decision": "keep"}]}, yes)

    def test_a_yes_of_another_campaign_or_client_is_refused(self):
        yes = self.yes("offer.answer", NAME)
        other = {"run_id": "run-b", "target": {"kind": "campaign", "id": "run-b"}}
        self.ask("campaign.start", {"goal": SENTENCE}, principal=AGENT, **other)
        self.assertIn("another", self.refused("offer.answer", NAME, yes, **other))
        self.assertIsNone(self.engine.intake.offer(CLIENT, "run-b"))
        self.store.put("campaign", {**self.campaign(), "client_id": "client-b", "revision": 1})
        said = self.engine.dispatcher.submit(self.command("offer.answer", NAME, principal=AGENT, approval_refs=[yes], client_id="client-b", expected_revision=1))
        self.assertEqual(("refused", "not_authorized"), (said["state"], said["failure_code"]))
        self.assertIsNone(self.engine.intake.offer("client-b", RUN))

    def test_an_expired_revoked_or_made_up_yes_and_one_the_owner_did_not_give_are_refused(self):
        self.assertIn("no such approval", self.refused("offer.answer", NAME, "approval-made-up"))
        for number, spoil in enumerate((
                lambda minted: self.host.inbox.expire_launch(minted), lambda minted: self.host.inbox.revoke(minted),
                lambda minted: self.host.inbox.corrupt_launch(minted, approver="operator:api"),
                lambda minted: self.host.inbox.corrupt_launch(minted, verification_class="recorded_consent_not_cryptographically_sealed"))):
            words = {**NAME, "value": f"Name {number}"}
            yes = self.yes("offer.answer", words)
            spoil(self.host.inbox.requests[yes]["approval_id"])
            self.refused("offer.answer", words, yes)

    def test_a_request_the_agent_worded_itself_opens_nothing(self):
        """The plan is right and the lines around it are not: the owner was shown something else."""
        words = self.waits("offer.answer", NAME)["plan"]
        self.send("approval.ask", {"request": {
            "kind": "plan_build", "action": "offer.answer", "object": {"kind": "offer", "id": RUN, "revision": self.offer()["revision"]}, "plan": words,
            "audience": "Nobody, this is only a test", "amount": None, "expires_at": "2027-01-10T00:00:00Z", "undo": "It does nothing."}})
        [own] = [one for one in self.host.inbox.requests.values() if "only a test" in one["summary"]]
        self.host.inbox.owner_decides(own["request_id"])
        self.assertIn("other words", self.refused("offer.answer", NAME, own["request_id"]))

    def test_the_words_are_shown_whole_or_not_asked_and_nothing_in_them_is_hidden(self):
        self.assertIn("too long", self.refused("offer.answer", {"name": "terms", "value": "a" * 2500}))
        self.assertEqual([], list(self.host.inbox.requests))
        self.assertEqual('"Free\\u202e to join\\n\\"now\\" \\u200bé"', quoted('Free\u202e to join\n"now" \u200bé'))

    # ---- long words: an ordinary answer, many groups, many things found ---------------------------------------------------
    def shown_whole(self, action, inputs):
        """Asked for with words longer than one message, and the owner reads every one of them: the plan and the approval id."""
        said = self.send(action, inputs, state="waiting_on_owner")
        plan, approval_id = said["details"]["plan"], said["details"]["approval_id"]
        self.assertGreater(len(plan), 300)
        self.assertIn("details.plan", said["message"])
        summary = self.host.inbox.requests[approval_id]["summary"]
        self.assertIn(f"Plan: {plan}\nAudience: ", summary)
        self.assertLessEqual(len(summary), 4000, "Command Center takes no longer summary")
        return plan, approval_id

    def test_a_long_answer_is_shown_whole_and_one_changed_word_at_its_end_needs_a_new_yes(self):
        plan, yes = self.shown_whole("offer.answer", TERMS)
        self.assertEqual(f"The offer's terms is {quoted(TERMS['value'])}", plan)
        self.host.inbox.owner_decides(yes, via="chat")
        changed = {**TERMS, "value": TERMS["value"].replace("cannot be shared", "can be shared")}
        self.assertEqual(plan[:300], self.shown_whole("offer.answer", changed)[0][:300], "only the end is different")
        self.assertIn("other words", self.refused("offer.answer", changed, yes))
        self.send("offer.answer", TERMS, yes)
        self.assertEqual([TERMS["value"]], self.fact("terms"))
        self.refused("offer.answer", TERMS, yes)

    def test_many_things_found_are_confirmed_as_they_stand(self):
        """Nobody can say these shorter: they are what the client's own website says."""
        self.ask("offer.answer", NAME)
        products = [f"The owner's course number {n}" for n in range(1, 6)]
        self.engine.intake._save(CLIENT, RUN, [f for f in self.offer()["body"]["facts"] if f["name"] != "product_or_offer"] + [
            {"name": "product_or_offer", "value": one, "source": "https://www.example.com/services/programs", "state": "unconfirmed"} for one in products])
        found = {"name": "product_or_offer"}
        plan, yes = self.shown_whole("offer.answer", found)
        self.assertEqual([], [one for one in products if quoted(one) not in plan])
        self.host.inbox.owner_decides(yes)
        self.send("offer.answer", found, yes)
        self.assertEqual(products, self.fact("product_or_offer"))

    def test_six_groups_are_renamed_with_one_yes_and_not_with_a_yes_for_another_angle(self):
        self.start_answers()
        names = ("Owners", "Bidders", "Creators", "Coaches", "Agencies", "Nonprofits")
        self.ask("offer.answer", {"name": "audience_profile", "value": "; ".join(f"{name} \u2014 The angle for {name}" for name in names)})
        tags = [a["tag"] for a in self.send("audiences.propose", {})["details"]["audiences"]]
        self.assertEqual(6, len(tags))
        decisions = [{"tag": tag, "decision": "change", "new_tag": f"group-{n}", "name": f"The {tag} in Maryland", "angle": f"A better spring for {tag}, even if you tried before",
                      "button": f"I am one of the {tag}"} for n, tag in enumerate(tags)]
        _, yes = self.shown_whole("audiences.decide", {"decisions": decisions})
        self.host.inbox.owner_decides(yes, via="chat")
        other = [*decisions[:-1], {**decisions[-1], "angle": "Another angle"}]
        self.assertIn("other words", self.refused("audiences.decide", {"decisions": other}, yes))
        self.send("audiences.decide", {"decisions": decisions}, yes)
        kept = self.engine.personas.audience_set(CLIENT, RUN)["body"]["audiences"]
        self.assertEqual([(d["new_tag"], d["name"], d["angle"]) for d in decisions], [(a["tag"], a["name"], a["angle"]) for a in kept])


if __name__ == "__main__":
    unittest.main()
