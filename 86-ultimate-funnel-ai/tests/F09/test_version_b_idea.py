"""What version B is built as is the idea the owner's card named, in plain words."""
import sys
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from world import World, command, shape, tables, unittest  # noqa: E402

from ufa.campaign.commands import ideas  # noqa: E402
from ufa.campaign.composition import own_actions  # noqa: E402
from ufa.core.contracts import records, validate  # noqa: E402

CARD = "Version B changes only the opening claim, the big headline at the top: \"Print one sunrise of your own in four weeks.\" All else stays."
OWN = "Print one sunrise of your own in four weeks."


def ask_for(plan, number=1):
    request = shape("approval_request", kind="plan_build", action="page.build_version_b", object={"kind": "campaign", "id": "run-a"}, plan=plan, amount=None)
    return command("approval.ask", number, target={"kind": "campaign", "id": "run-a"}, expected_revision=1, inputs={"request": request})


class TestTheIdeaOfVersionB(World):
    def build(self, idea, number, *yes, **more):
        ask = command("page.build_version_b", number, approval_refs=list(yes))
        return self.dispatcher.submit({**ask, "inputs": {**ask["inputs"], "idea": idea, **more}})

    def yes_to(self, plan, number):
        approval = self.dispatcher.submit(ask_for(plan, number))["details"]["approval_id"]
        self.approvals.owner_decides("client-a", approval, "approved")
        return approval

    def test_the_agent_reads_what_each_code_means(self):
        idea = validate.load("common.json")["$defs"]["idea"]
        self.assertEqual(idea["enum"], list(ideas.IDEAS))
        for code, words in ideas.IDEAS.items():
            self.assertIn(f"{code}: {words}.", idea["description"])
            self.assertEqual([code], ideas.said(f"{ideas.SAY}{words}: new words"), "no idea's words hide in another's")

    def test_a_card_that_does_not_name_one_idea_is_not_shown(self):
        for number, plan in enumerate(("Only the opening promise changes, to: Print one sunrise.", "Build version B as idea B3.",
                                       f"{CARD} Version B changes only the words on the button."), 1):
            refused = self.dispatcher.submit(ask_for(plan, number))
            self.assertEqual("refused", refused["state"], plan)
            self.assertIn("Version B changes only ...", refused["message"])
        self.assertEqual("done", self.dispatcher.submit(ask_for(CARD, 9))["state"])

    def test_only_the_idea_on_the_card_is_built(self):
        approval = self.yes_to(CARD, 1)
        other = self.build("B1", 2, approval)
        self.assertEqual(("refused", "invalid_input"), (other["state"], other["failure_code"]))
        self.assertIn("yes to idea B3, the opening claim", other["message"])
        self.assertEqual([], [name for name in self.handled() if name == "page.build_version_b"])
        self.assertEqual("done", self.build("B3", 3, approval, words=OWN)["state"])

    def test_the_owners_own_new_words_are_the_ones_on_the_card(self):
        bare = f"{ideas.SAY}{ideas.IDEAS['B3']}: {OWN}"
        self.assertIn("in double quotes", self.dispatcher.submit(ask_for(bare, 1))["message"])
        approval = self.yes_to(CARD.replace('\"', "\u201c", 1).replace('\"', "\u201d"), 2)
        for number, more in enumerate(({}, {"words": "Finish the photos you want to print"}), 3):
            refused = self.build("B3", number, approval, **more)
            self.assertEqual("refused", refused["state"])
            self.assertIn(OWN, refused["message"])
        self.assertEqual("done", self.build("B3", 5, approval, words=OWN)["state"])
        writers = self.yes_to(f"{ideas.SAY}{ideas.IDEAS['B4']}. {ideas.WRITER}", 6)
        self.assertEqual("refused", self.build("B4", 7, writers, words="Come along")["state"])
        self.assertEqual("done", self.build("B4", 8, writers)["state"])

    def test_new_words_with_a_quote_inside_are_taken_whole(self):
        """'Get "fit" now' was refused with 'send them as words, exactly: Get', and 'Get' was built."""
        claim, number = f"{ideas.SAY}{ideas.IDEAS['B3']}: ", 0
        for shown, whole, piece in (('"Get "fit" now." The "Start" button stays.', 'Get "fit" now.', "Get"),
                                    ('"Say "yes"". All else stays.', 'Say "yes"', 'Say "yes'),
                                    ('""Fit" is a feeling" instead of "Train more".', '"Fit" is a feeling', "Fit"),
                                    ('"Get \u201cfit\u201d now."', "Get \u201cfit\u201d now.", "Get"),
                                    ("\u201cGet \u201cfit\u201d now.\u201d All else stays.", "Get \u201cfit\u201d now.", "Get"),
                                    ('\u201cLose 3" in four weeks.\u201d The "Start" button stays.', 'Lose 3" in four weeks.', "Lose 3")):
            with self.subTest(shown):
                approval, number = self.yes_to(claim + shown, number + 1), number + 3
                refused = self.build("B3", number - 1, approval, words=piece)
                self.assertEqual("refused", refused["state"], "a cut-off piece is not what the owner said yes to")
                self.assertTrue(refused["message"].endswith(f"exactly: {whole}"), refused["message"])
                self.assertEqual("done", self.build("B3", number, approval, words=whole)["state"])

    def test_new_words_with_unusual_spaces_are_taken_as_the_card_shows_them(self):
        """Words with two spaces, a non-breaking space or a tab were refused once, naming single-spaced words."""
        claim = f"{ideas.SAY}{ideas.IDEAS['B3']}: "
        for number, sent in enumerate(("Print  one sunrise of your own in four weeks.",
                                       "Print\u00a0one sunrise of your own in four weeks.",
                                       "Print\tone sunrise of your own in four weeks."), 1):
            with self.subTest(sent):
                approval = self.yes_to(claim + f'"{sent}" All else stays.', number * 10)
                self.assertEqual("done", self.build("B3", number * 10 + 1, approval, words=sent)["state"])
                handled = [one for one in self.modules["skill71"].handled if one["action"] == "page.build_version_b"]
                self.assertEqual("Print one sunrise of your own in four weeks.", handled[-1]["inputs"]["words"],
                                 "the folded words are what the adapter checks and puts on the page")

    def test_a_card_that_does_not_show_where_the_new_words_end_is_not_shown_and_not_built(self):
        claim, number = f"{ideas.SAY}{ideas.IDEAS['B3']}: ", 0
        for shown in ('"Lose 3" in four weeks." All else stays.', '"Frame 5" prints and 7" prints"', '"Get "fit now." All else stays.', '"Get fit now.'):
            with self.subTest(shown):
                refused, number = self.dispatcher.submit(ask_for(claim + shown, number + 1)), number + 3
                self.assertEqual("refused", refused["state"])
                self.assertIn("Put \u201c before them and \u201d after them", refused["message"])
                with mock.patch.object(ideas, "check"):  # a yes given before such a card was refused
                    approval = self.yes_to(claim + shown, number - 1)
                refused = self.build("B3", number, approval, words="Get")
                self.assertEqual("refused", refused["state"])
                self.assertIn("ask for a new yes", refused["message"])
                self.assertNotIn("exactly:", refused["message"])
        approval = self.yes_to(claim + '"Fit" is "now"', number + 1)  # the owner's own quotes, and none around the words
        self.assertIn("ask for a new yes", self.build("B3", number + 2, approval, words='"Fit" is "now"')["message"])

    def test_the_agent_is_told_there_is_no_promise_to_look_for(self):
        for inputs in (tables.actions()["page.build"]["inputs"], tables.actions()["destination.save"]["inputs"], own_actions.INPUTS["pages.plan"]):
            found, _ = validate.resolve(inputs["properties"]["promise_id"]["$ref"], "actions.json")
            self.assertIn("else the page_key", found["description"])
        self.assertIn("send this command again at once", tables.actions()["page.build"]["inputs"]["description"])

    def test_a_card_says_that_the_page_holds_the_promise_only_when_it_is_saved(self):
        """Two real cards said 'The page repeats your promise, word for word', and neither page had it."""
        def card(plan, number):
            asked = ask_for(plan, number)
            asked["inputs"]["request"]["action"] = "page.build"
            return self.dispatcher.submit(asked)

        told = "Build one page. The page repeats your promise, word for word: Print one sunrise."
        body = shape("offer")
        body["facts"] = [one for one in body["facts"] if one["name"] != "promise"]
        offer = lambda facts, number: self.store.put("offer", records.new(  # noqa: E731
            "stored_record", **{key: ask_for(told)[key] for key in ("client_id", "workspace_id", "location_id", "run_id")}, kind="offer", record_id="offer-of-the-card",
            revision=number, body={**body, "facts": facts}))
        offer(body["facts"], 1)
        refused = card(told, 1)
        self.assertEqual("refused", refused["state"])
        self.assertIn("offer.answer under the name promise", refused["message"])
        self.assertEqual("done", card("Build one page. It repeats the ad's own promise.", 2)["state"], "the ad's is another one, kept by its own check")
        offer([*body["facts"], {"name": "promise", "value": "Print one sunrise.", "source": "the owner", "state": "confirmed"}], 2)
        self.assertEqual("done", card(told, 3)["state"])


if __name__ == "__main__":
    unittest.main()
