"""One page asked for is one page built: the owner's yes to `pages.plan` shows how many pages that is, and no other yes counts for it."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from world import CLIENT, RUN, World  # noqa: E402

from ufa.campaign.commands import ideas  # noqa: E402
from ufa.campaign.composition import own_actions  # noqa: E402
from ufa.core.contracts import tables  # noqa: E402

AGENT = {"kind": "agent", "id": "agent-1"}
ONE = "Build one sales page, version A."
PLAN = {"promise_id": "promise-1"}


class TestOnePageAsked(World):
    def ask_for(self, plan, action="pages.plan", state="done"):
        return self.ask("approval.ask", {"request": {
            "kind": "plan_build", "action": action, "object": {"kind": "campaign", "id": RUN}, "plan": plan, "audience": "Solo owners",
            "amount": None, "expires_at": "2027-01-10T00:00:00Z", "undo": "Nothing is live yet."}}, state=state, principal=AGENT)

    def yes_to(self, plan, action="pages.plan"):
        approval_id = self.ask_for(plan, action)["details"]["approval_id"]
        self.host.inbox.owner_decides(approval_id, via="chat")
        return approval_id

    def pages(self):
        return sorted(one["record_id"] for one in self.store.find(CLIENT, "page_revision", run_id=RUN))

    def test_the_card_says_how_many_pages_and_only_that_yes_builds_them(self):
        self.start("chat")
        early = self.ask_for(ONE, state="refused")["message"]
        self.assertIn("no audience set is confirmed yet", early)
        self.assertIn(ideas.ONE_PAGE, early)
        groups = len(self.audiences())
        count = 1 + 2 * groups
        words = ideas.page_count(groups)
        self.assertIn(f"This builds {count} pages: one main page", words)

        for plan in (ONE, "Build all pages.", ideas.page_count(groups + 1)):
            said = self.ask_for(plan, state="refused")
            self.assertEqual("invalid_input", said["failure_code"])
            self.assertIn(ideas.ONE_PAGE, said["message"])
            self.assertIn(words, said["message"], "the agent reads the whole sentence it has to show")

        one_page = self.yes_to(ONE, "page.build")
        refused = self.ask("pages.plan", PLAN, state="refused", principal=AGENT, approval_refs=[one_page])
        self.assertIn("The owner's yes was not to these pages.", refused["message"])
        self.assertIn(words, refused["message"])
        self.assertEqual([], self.pages(), "nothing was built")

        approval_id = self.yes_to(f"A page for everybody. {words} Nothing goes live.")
        self.assertIn(words, self.host.inbox.requests[approval_id]["summary"], "the owner reads the number")
        self.ask("pages.plan", PLAN, principal=AGENT, approval_refs=[approval_id])
        built = {page.rsplit(":", 1)[0] + page[-2:] for page in self.pages()}
        self.assertEqual(count, len(built), built)

    def test_the_agent_reads_which_command_builds_one_page(self):
        self.assertIn("One page the owner asked for is page.build, never this", own_actions.INPUTS["pages.plan"]["description"])
        self.assertIn("never pages.plan", tables.actions()["page.build"]["inputs"]["description"])
        self.assertEqual("This builds 3 pages: one main page, and for the one group of people a page in two versions, A and B.", ideas.page_count(1))


if __name__ == "__main__":
    unittest.main()
