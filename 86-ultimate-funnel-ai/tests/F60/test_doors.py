"""F60-A4 and F60-A6: all three doors on one campaign, both ways of working, and the cards they move."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from world import CLIENT, LOCATION, RUN, SENTENCE, World  # noqa: E402

from ufa.core.contracts import records  # noqa: E402

SEO = {"title": "Evening class", "description": "Outline your book in one evening.", "keywords": ["evening class", "outline your", "register"],
       "author": "Example Company", "canonical": "https://www.example.com/solo"}
NO_APP = "The app is not turned on for you yet. I can do it here."


def board(store, client_id, run_id):
    """The one main card and the stage cards K03's step events give, each with the door that last moved it."""
    events = [e for e in store.events(client_id, run_id) if e["event_type"] == "step"]
    stages = {}
    for event in events:
        if event.get("stage"):
            stages[event["stage"]] = {"state": event["stage_state"], "step": event["step"],
                                      "door": (event.get("origin") or {}).get("door"), "line": event["line"]}
    return {"main": {"door": (events[-1].get("origin") or {}).get("door") if events else None, "steps": len(events)},
            "stages": stages}


class TestTheThreeDoors(World):
    def test_a4_both_ways_one_record_one_chain_one_approval_per_decision(self):
        # chat starts the campaign in do_it_for_me: one sentence, audiences, pages, the default page's look
        planned = self.plan_pages(door="chat")
        self.assertTrue(planned["details"]["question_added"])
        self.assertEqual("do_it_for_me", self.campaign()["working_mode"])
        # the owner takes the wheel from claude-nine
        self.ask("campaign.set_mode", {"working_mode": "drive_it_myself"}, door="claude-nine")
        self.assertEqual("drive_it_myself", self.campaign()["working_mode"])
        # the exact words change on the page for solo owners, one revision more in the same chain
        changed = self.ask("page.change_text", {"page_key": "solo", "version": "A", "revision": 1, "offset": None,
                                                "old_text": "Start today", "new_text": "Start this evening"},
                           target=self.page_target("solo", "A"), door="claude-nine")
        self.assertEqual((2, 1), (changed["details"]["revision"], changed["details"]["undo_point"]))
        self.assertIn("Start today", self.host.fetch_file(CLIENT, RUN, self.page("solo", "A", 1)["body"]["html_file"]).decode("utf-8"))
        self.assertIn("Start this evening", self.host.fetch_file(CLIENT, RUN, self.page("solo", "A", 2)["body"]["html_file"]).decode("utf-8"))
        # it is installed into Convert & Flow by Skill 6 (chat)
        installed = self.ask("page.install", {"page_key": "solo", "version": "A", "revision": 2, "funnel_id": None,
                                              "funnel_name": "Evening class", "page_id": None, "page_name": "Solo owners",
                                              "path": "/solo", "seo": SEO, "chooser_file": None},
                             target=self.page_target("solo", "A"), door="chat")
        page_id = installed["details"]["page_id"]
        # the yes is asked from chat, decided in Command Center, and a second tap in chat stands no new record
        asked = self.ask("approval.ask", {"request": {
            "kind": "publish", "action": "page.publish", "object": {"kind": "page", "id": f"{RUN}:solo:A", "revision": 2},
            "plan": "Publish the page for solo owners.", "audience": "Solo owners who clicked the ad", "amount": None,
            "expires_at": "2027-01-10T00:00:00Z", "undo": "Empty the Domain field of the funnel, and the page has no public address."}},
            target=self.page_target("solo", "A"), door="chat")
        approval_id = asked["details"]["approval_id"]
        self.assertEqual("pending", asked["details"]["status"])
        self.host.inbox.owner_decides(approval_id, via="page")
        self.host.inbox.second_attempt(approval_id, via="chat")
        # the same yes lets claude-nine publish it; the owner confirms the app is not on
        published = self.ask("page.publish", {"page_key": "solo", "version": "A", "revision": 2, "page_id": page_id},
                             target=self.page_target("solo", "A"), door="claude-nine", approval_refs=[approval_id])
        self.assertEqual("https://www.example.com/solo", published["details"]["address"])
        opened = self.ask("campaign.open_workspace", door="chat")
        self.assertEqual((NO_APP, False), (opened["message"], opened["details"]["app_turned_on"]))
        # the queued Command Center action hands the wheel back: do_it_for_me again
        queued = self.command("campaign.set_mode", {"working_mode": "do_it_for_me"}, door="app")
        ran = self.from_queue(queued)
        self.assertEqual(["done"], [r["state"] for r in ran])
        self.assertEqual("do_it_for_me", self.campaign()["working_mode"])

        # one campaign row; one chain of revisions; one release for the one change; one yes for the one decision
        self.assertEqual(1, len(self.store.find(CLIENT, "campaign")))
        self.assertEqual("do_it_for_me", self.campaign()["working_mode"])
        self.assertEqual([1, 2, None], [self.page("solo", "A", n) and self.page("solo", "A", n)["revision"] for n in (1, 2, 3)])
        releases = self.store.find(CLIENT, "release", run_id=RUN)
        self.assertEqual([("applied", 2)], [(r["state"], r["observed_version"]) for r in releases])
        self.assertEqual((True, True), (releases[0]["before"]["page"].endswith("/solo/A/r1.html"),
                                        releases[0]["after"]["page"].endswith("/solo/A/r2.html")))
        self.assertEqual(1, len(self.store.find(CLIENT, "approval_request", run_id=RUN)))
        self.assertEqual(1, len(self.host.inbox.requests))
        self.assertEqual(1, self.host.inbox.mints)
        doors = {(e.get("origin") or {}).get("door") for e in self.events("step")}
        self.assertEqual({"chat", "claude-nine", "app"}, doors)
        self.assertEqual(1, len(self.store.find(CLIENT, "skill06_publish", run_id=RUN)))

    def test_a6_three_doors_one_set_of_cards_and_the_board_moves_with_the_gateway_down(self):
        self.plan_pages(door="chat")
        first = board(self.store, CLIENT, RUN)
        self.assertLessEqual(1 + len(first["stages"]), 6)
        self.assertEqual("chat", first["main"]["door"])
        self.assertEqual("chat", first["stages"]["plan"]["door"])
        # claude-nine changes the words: the pages card moves
        self.ask("page.change_text", {"page_key": "solo", "version": "A", "revision": 1, "offset": None,
                                      "old_text": "Start today", "new_text": "Start this evening"},
                 target=self.page_target("solo", "A"), door="claude-nine")
        second = board(self.store, CLIENT, RUN)
        self.assertEqual("claude-nine", second["main"]["door"])
        self.assertEqual(("claude-nine", "page.change"), (second["stages"]["pages"]["door"], second["stages"]["pages"]["step"]))
        self.assertLessEqual(1 + len(second["stages"]), 6)
        # a queued Command Center action undoes it: the pages card moves again
        undone = self.from_queue(self.command("page.undo", {"page_key": "solo", "version": "A", "revision": 2, "undo_point": 1},
                                              target=self.page_target("solo", "A"), door="app"))
        self.assertEqual(["done"], [r["state"] for r in undone])
        third = board(self.store, CLIENT, RUN)
        self.assertEqual(("app", "page.undo"), (third["stages"]["pages"]["door"], third["stages"]["pages"]["step"]))
        # the OpenClaw gateway is stopped: the stage cards still move when the queued action runs
        self.host.view = "down"
        sent_before = len(self.host.sent)
        again = self.from_queue(self.command("page.change_text", {"page_key": "solo", "version": "A", "revision": 3, "offset": None,
                                                                  "old_text": "Start today", "new_text": "Begin this evening"},
                                             target=self.page_target("solo", "A"), door="app"))
        self.assertEqual(["done"], [r["state"] for r in again])
        fourth = board(self.store, CLIENT, RUN)
        self.assertEqual("app", fourth["stages"]["pages"]["door"])
        self.assertNotEqual(third["stages"]["pages"]["line"], fourth["stages"]["pages"]["line"])
        self.assertEqual("Changed the words", fourth["stages"]["pages"]["line"][:17])
        self.assertEqual(sent_before, len(self.host.sent))  # nothing reached the stopped gateway; the cards still moved
        self.assertEqual([RUN], [r["run_id"] for r in self.store.find(CLIENT, "campaign")])
        self.assertLessEqual(1 + len(fourth["stages"]), 6)
        for door in ("chat", "claude-nine", "app"):
            self.assertIn(door, {(e.get("origin") or {}).get("door") for e in self.events("step")})


if __name__ == "__main__":
    unittest.main()
