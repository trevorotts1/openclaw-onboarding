"""What version B is built as is the idea the owner's card named, in plain words."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from world import World, command, shape, tables, unittest  # noqa: E402

from ufa.campaign.commands import ideas  # noqa: E402
from ufa.campaign.composition import own_actions  # noqa: E402
from ufa.core.contracts import validate  # noqa: E402

CARD = "Version B changes only the opening claim, the big headline at the top: Print one sunrise of your own in four weeks."


def ask_for(plan, number=1):
    request = shape("approval_request", kind="plan_build", action="page.build_version_b", object={"kind": "campaign", "id": "run-a"}, plan=plan, amount=None)
    return command("approval.ask", number, target={"kind": "campaign", "id": "run-a"}, expected_revision=1, inputs={"request": request})


class TestTheIdeaOfVersionB(World):
    def build(self, idea, number, *yes):
        ask = command("page.build_version_b", number, approval_refs=list(yes))
        return self.dispatcher.submit({**ask, "inputs": {**ask["inputs"], "idea": idea}})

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
        approval = self.dispatcher.submit(ask_for(CARD))["details"]["approval_id"]
        self.approvals.owner_decides("client-a", approval, "approved")
        other = self.build("B1", 2, approval)
        self.assertEqual(("refused", "invalid_input"), (other["state"], other["failure_code"]))
        self.assertIn("yes to idea B3, the opening claim", other["message"])
        self.assertEqual([], [name for name in self.handled() if name == "page.build_version_b"])
        self.assertEqual("done", self.build("B3", 3, approval)["state"])

    def test_the_agent_is_told_there_is_no_promise_to_look_for(self):
        for inputs in (tables.actions()["page.build"]["inputs"], tables.actions()["destination.save"]["inputs"], own_actions.INPUTS["pages.plan"]):
            found, _ = validate.resolve(inputs["properties"]["promise_id"]["$ref"], "actions.json")
            self.assertIn("else the page_key", found["description"])
        self.assertIn("send this command again at once", tables.actions()["page.build"]["inputs"]["description"])


if __name__ == "__main__":
    unittest.main()
