"""F60-A5 and F60-A8: the example of What-Ultimate-Funnel-Does.md, walked offline from one sentence to the weekly report."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from world import CLIENT, LOCATION, RUN, SENTENCE, World, neighbour  # noqa: E402

support = neighbour("F43", "support")
from ufa.core.contracts import records  # noqa: E402
from ufa.experiments.assignment import chooser  # noqa: E402
from ufa.journeys.forms import marks, restrictions  # noqa: E402

REPORT_WEEK = {"start": "2026-12-14T00:00:00Z", "end": "2026-12-21T00:00:00Z"}
PLACES = ("meta", "google_search", "youtube", "tiktok", "email", "text")


class TestTheExample(World):
    def choose(self, href):
        """(F21's rule, the saved chooser script run by Node) for one click on one address."""
        destination = self.destination()
        expected = support.engine_choice(destination, href=href, share_key="visit-1")
        out = support.run_chooser(self.chooser_script, href=href, storage={chooser.SHARE_KEY: "visit-1"})
        self.assertIsNone(out["thrown"], out["thrown"])
        self.assertEqual(expected["page_key"], out["result"]["chosen_page_key"], href)
        return expected, out

    def sign_up(self, page_key, version, contact, source):
        """One web form submission for one page version, through F27's intake and F36's ledger (F60's Counting)."""
        copy = records.new("stored_record", client_id=CLIENT, workspace_id="workspace-a", location_id=LOCATION, run_id=RUN,
                           kind="form_copy", record_id=f"{RUN}:{page_key}:{version}:copy", revision=1,
                           body={"page_key": page_key, "version": version, "form_id": f"form-{page_key}-{version}",
                                 "version_tag": marks.version_tag(page_key, version)})
        self.store.put("form_copy", copy)
        submission = {"client_id": CLIENT, "workspace_id": "workspace-a", "location_id": LOCATION, "run_id": RUN,
                      "form_id": f"form-{page_key}-{version}", "source_record_id": source, "channel": restrictions.WEB_CHANNEL,
                      "state": "completed", "environment": "live", "page_key": page_key, "version": version,
                      "contact_id": contact, "audience_tag": "solo", "occurred_at": "2026-12-17T12:00:00Z"}
        return self.engine.counting.sign_up(submission, entries=restrictions.entries(self.store.find(CLIENT, "form_copy", run_id=RUN)))

    def test_the_whole_promise_once(self):
        planned = self.plan_pages()
        self.assertTrue(planned["details"]["question_added"])

        # one sentence; three audiences confirmed
        self.assertEqual(SENTENCE, self.campaign()["goal"])
        kept = self.engine.personas.audience_set(CLIENT, RUN)["body"]["audiences"]
        self.assertEqual(["solo", "contracts", "creators"], [a["tag"] for a in kept])

        # two stored revisions for each audience page, each with a passing look receipt; version B with its record
        for audience in kept:
            key = audience["tag"].replace("-", "_")
            for version in ("A", "B"):
                page = self.page(key, version)
                self.assertEqual("passed", page["body"]["look_receipt"]["status"], (key, version))
                self.assertFalse(page["body"]["needs_look"])
            self.assertTrue(self.page(key, "B")["body"]["version_b"], key)
            self.assertEqual(self.page(key, "A")["body"]["design_record"]["layout"],
                             self.page(key, "B")["body"]["design_record"]["layout"])

        # the one question on the default page only, as plain links, and the default page passed its look after
        plan = self.engine.personas.plan(CLIENT, RUN)["body"]
        self.assertTrue(plan["question"]["added"])
        self.assertEqual("main", plan["question"]["for_page_key"])
        main = self.page("main", "A")
        self.assertIsNone(self.page("main", "B"))
        self.assertEqual("passed", main["body"]["look_receipt"]["status"])
        self.assertFalse(main["body"]["needs_look"])
        html = self.host.fetch_file(CLIENT, RUN, main["body"]["html_file"]).decode("utf-8")
        self.assertIn("Which sounds most like you?", html)
        for choice in plan["question"]["choices"]:
            self.assertIn(choice["address"].replace("&", "&amp;"), html)
        self.assertNotIn("Which sounds most like you?", self.host.fetch_file(CLIENT, RUN, self.page("solo", "A")["body"]["html_file"]).decode("utf-8"))

        # tags and the link list: one approved tag per page and its tagged link for every place
        destination = self.destination()
        pages = {page["page_key"]: page for page in destination["pages"]}
        self.assertEqual({"solo": "solo", "contracts": "contracts", "creators": "creators"},
                         {key: page["rules"]["audience_tag"] for key, page in pages.items() if page["rules"]})
        self.assertEqual(sorted(PLACES), sorted({link["place"] for link in plan["links"]}))
        for link in plan["links"]:
            tag = pages[link["page_key"]]["rules"]["audience_tag"]
            self.assertEqual(tag, link["audience_tag"])
            self.assertTrue(link["address"].startswith(f"https://www.example.com/{link['page_key']}?"))
            self.assertIn(f"aud={tag}", link["address"])
            self.assertIn("visit_ref=visit%3A", link["address"])
        self.assertEqual(18, len(plan["links"]))
        self.assertEqual(24, len(self.engine.routes.links(CLIENT, RUN)))  # main and three audience pages, six places

        self.assertEqual([], self.host.skill6.requests)
        self.assertEqual([], self.host.inbox.http_calls)
        self.assertEqual([], self.host.board)

        # a split is planned for each audience page and not one has started
        experiments = self.store.find(CLIENT, "experiment", run_id=RUN)
        self.assertEqual(["contracts", "creators", "solo"], sorted(e["route"]["page_key"] for e in experiments))
        self.assertTrue(all(e["state"] == "planned" for e in experiments))
        self.assertEqual([], self.store.find(CLIENT, "split_run", run_id=RUN))

        # the owner's yes puts the pages live (F21's own save); the choice function and the chooser agree on four clicks
        live = [dict(page, state="published") for page in destination["pages"]]
        self.ask("destination.save", {"destination_id": destination["destination_id"], "promise_id": destination["promise_id"],
                                      "target": destination["target"], "approved_tags": destination["approved_tags"],
                                      "default_page_key": destination["default_page_key"],
                                      "default_approval_id": destination["approved_default"]["approval_id"], "pages": live},
                 target={"kind": "destination", "id": destination["destination_id"]})
        # the chooser is built for the live pages and not installed
        built = self.ask("chooser.build", {"destination_id": destination["destination_id"]})
        chooser_file = built["details"]["chooser_file"]
        self.chooser_script = self.host.fetch_file(CLIENT, RUN, chooser_file).decode("utf-8")
        self.assertIn(chooser.MARK, self.chooser_script)
        self.assertNotIn(chooser.PLACEHOLDER, self.chooser_script)
        self.assertEqual([], self.host.skill6.requests)
        # a click lands on the main address with its labels and the chooser sends it on, whichever page the label names
        tagged, out = self.choose("https://www.example.com/?aud=solo&visit_ref=visit%3Asolo%3Astop-being-the-whole-company")
        self.assertEqual(("solo", "ad_set", "sent"), (tagged["page_key"], tagged["source_precision"], out["result"]["status"]))
        self.assertTrue(out["navigated_to"].startswith("https://www.example.com/solo?"), out["navigated_to"])
        searched, out = self.choose("https://www.example.com/?aud=contracts&keyword=how%20to%20win%20government%20contracts")
        self.assertEqual(("contracts", "sent"), (searched["page_key"], out["result"]["status"]))
        self.assertTrue(out["navigated_to"].startswith("https://www.example.com/contracts"), out["navigated_to"])
        answered, out = self.choose("https://www.example.com/?aud=contracts&pick=1")
        self.assertEqual(("contracts", "own_answer", "sent"), (answered["page_key"], answered["source_precision"], out["result"]["status"]))
        self.assertTrue(out["navigated_to"].startswith("https://www.example.com/contracts?"), out["navigated_to"])
        untagged, out = self.choose("https://www.example.com/")
        self.assertEqual(("main", "default", "stay"), (untagged["page_key"], untagged["source_precision"], out["result"]["status"]))
        self.assertIsNone(out["navigated_to"])

        # one stand-in sign-up per version, each sent twice, is counted once
        first = self.sign_up("solo", "A", "contact-a", "sub-a-1")
        again = self.sign_up("solo", "A", "contact-a", "sub-a-2")
        other = self.sign_up("solo", "B", "contact-b", "sub-b-1")
        twice = self.sign_up("solo", "B", "contact-b", "sub-b-2")
        self.assertEqual(("registered", "duplicate", "registered", "duplicate"),
                         (first["state"], again["state"], other["state"], twice["state"]))
        lines = self.engine.outcomes.lines(CLIENT, LOCATION, RUN)
        self.assertEqual(2, len(lines))
        self.assertEqual(sorted([("A", "contact-a"), ("B", "contact-b")]), sorted((l["arm"], l["unit_id"]) for l in lines))

        # the weekly report prints a line per audience
        report = self.engine.reports.compose(CLIENT, REPORT_WEEK)
        names = [figure["name"] for figure in report["metrics"]]
        for tag in ("solo", "contracts", "creators"):
            self.assertIn(f"sign_ups_from_{tag}", names)
        text = self.host.fetch_file(CLIENT, RUN, report["text_file"]).decode("utf-8").lower()
        for tag in ("solo", "contracts", "creators"):
            self.assertIn(f"sign ups from {tag}", text)
        solo_line = next(f for f in report["metrics"] if f["name"] == "sign_ups_from_solo")
        self.assertEqual((2, "version A: 1, version B: 1"), (solo_line["value"], solo_line["note"]))

    def test_a_page_without_a_passing_look_or_without_version_b_stops_the_walk_by_name(self):
        self.start()
        self.audiences()
        self.ask("pages.plan", {"promise_id": "promise-1"})
        stopped = self.ask("pages.check_set", state="refused")
        self.assertIn("Page main version A has no passing look receipt.", stopped["message"])
        self.look_at("main")
        self.ask("pages.check_set")
        destination = self.destination()
        pages = []
        for page in destination["pages"]:
            pages.append({**page, "versions": [v for v in page["versions"] if not (page["page_key"] == "contracts" and v["version"] == "B")]}
                         if page["page_key"] == "contracts" else page)
        self.ask("destination.save", {"destination_id": destination["destination_id"], "promise_id": destination["promise_id"],
                                      "target": destination["target"], "approved_tags": destination["approved_tags"],
                                      "default_page_key": destination["default_page_key"],
                                      "default_approval_id": destination["approved_default"]["approval_id"], "pages": pages},
                 target={"kind": "destination", "id": destination["destination_id"]})
        stopped = self.ask("pages.check_set", state="refused")
        self.assertIn("Page contracts has no version B.", stopped["message"])


if __name__ == "__main__":
    unittest.main()
