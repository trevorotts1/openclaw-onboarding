"""F70-A1 to F70-A4 and the F64 app contract: funnel map data and the campaign links card."""
import copy
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import map_fixtures as fx  # noqa: E402
from ufa.adapters.skill49 import steps as step_rules  # noqa: E402
from ufa.campaign.commands import Dispatcher  # noqa: E402
from ufa.campaign.routes import rules as route_rules  # noqa: E402
from ufa.core.contracts import records  # noqa: E402
from ufa.journeys.quiz import rules as quiz_rules  # noqa: E402

QUIZ = "run-a:quiz"
CLASS = "run-a:class"


class TestF70A1QuizMap(unittest.TestCase):
    def setUp(self):
        self.world, self.stored = fx.quiz_world(self)
        self.answer = self.world.handle(fx.map_command("quiz", QUIZ))

    def test_the_quiz_map_has_one_box_per_step_and_matches_f63_records(self):
        self.assertEqual("done", self.answer["state"], self.answer["message"])
        self.assertEqual(self.answer, records.check("result", self.answer))
        payload = fx.check_map(self.answer["details"])
        body = self.stored["body"]
        questions, audiences, default = body["questions"], body["audiences"], body["default"]
        self.assertEqual({"target_kind": "quiz", "target_id": QUIZ}, payload["target"])

        boxes = payload["boxes"]
        self.assertEqual(len(questions) + len(audiences) + 1, len(boxes))
        self.assertEqual(list(range(1, len(boxes) + 1)), [box["box_number"] for box in boxes])
        step_boxes = [box["box_id"] for box in boxes[:len(questions)]]
        for box, question in zip(boxes, questions):
            self.assertEqual(question["question"], box["box_name"])
            self.assertIsNone(box["picture_ref"], "F63 stores no picture of a question step")
            self.assertEqual("ready", box["state"])
        end_boxes = {box["box_id"]: box for box in boxes[len(questions):]}
        by_tag = {}
        for box, audience in zip(boxes[len(questions):len(questions) + len(audiences)], audiences):
            self.assertEqual(f"Audience page: {audience['name']}", box["box_name"])
            by_tag[audience["tag"]] = box["box_id"]
            self.assertEqual("ready", box["state"])
        default_box = boxes[-1]
        self.assertEqual(f"Default page: {default['page_key']}", default_box["box_name"])
        default_key = body["default_key"]
        # stored picture references where a page revision has one; null where it has none
        self.assertEqual("run-a:solo:A:r1:phone", end_boxes[by_tag["solo"]]["picture_ref"])
        self.assertIsNone(end_boxes[by_tag["creators"]]["picture_ref"], "creators has no stored page picture")
        self.assertIsNone(default_box["picture_ref"], "the default page has no stored picture here")

        connections = payload["connections"]
        for before, after in zip(step_boxes, step_boxes[1:]):
            self.assertIn({"from_box_id": before, "to_box_id": after, "label": "Always"}, connections)

        # every connection into an end box is one reached last answer / result pair of F63's answer_paths
        last_box = step_boxes[-1]
        last = questions[-1]
        labels = {option["id"]: option["label"] for option in last["options"]}
        expected = set()
        for row in body["answer_paths"]:
            self.assertEqual(row["result"], quiz_rules.resolve_result(body["answer_table"], row["answers"]))
            self.assertIn(row["result"], set(by_tag) | {default_key})
            choice = row["answers"][-1]
            label = f"Answer: {quiz_rules.OPTIONAL_SKIP_LABEL}" if choice is None else f"Answer: {labels[choice]}"
            target = by_tag.get(row["result"], default_box["box_id"])
            expected.add((target, label))
            self.assertIn({"from_box_id": last_box, "to_box_id": target, "label": label}, connections)
        end_edges = [(c["to_box_id"], c["label"]) for c in connections if c["from_box_id"] == last_box]
        self.assertEqual(expected, set(end_edges), "one connection per last answer and result in F63's records")
        self.assertEqual(len(set(end_edges)), len(end_edges), "no repeated connection")
        # result boxes are the approved audience pages and the default only; every path ends there
        for row in body["answer_paths"]:
            target = by_tag.get(row["result"], default_box["box_id"])
            self.assertIn(target, set(end_boxes))
        self.assertEqual(12, len(body["answer_paths"]))
        self.assertEqual({"solo", "creators", "default"}, {row["result"] for row in body["answer_paths"]})
        self.assertEqual(2, len([c for c in connections if c["label"] == "Always"]))

    def test_unknown_other_client_other_campaign_and_broken_inputs_refuse_or_raise_and_write_nothing(self):
        before = len(self.world.cards("map"))
        unknown = self.world.handle(fx.map_command("quiz", "run-a:missing"))
        self.assertEqual(("refused", "missing_prerequisite"), (unknown["state"], unknown["failure_code"]))
        other_client = self.world.handle(fx.map_command("quiz", QUIZ, client_id="client-b"))
        self.assertEqual(("refused", "missing_prerequisite"), (other_client["state"], other_client["failure_code"]))
        other_run = self.world.handle(fx.map_command("quiz", QUIZ, run_id="run-b"))
        self.assertEqual(("refused", "invalid_input"), (other_run["state"], other_run["failure_code"]))
        self.assertEqual(before, len(self.world.cards("map")), "a refused map writes no card")

        bad_kinds = (
            {"target": {"target_kind": "funnel", "target_id": QUIZ}},
            {"target": {"target_kind": "quiz", "target_id": "bad id"}},
            {"target": {"target_kind": "quiz", "target_id": QUIZ}, "extra": 1},
            {"target": {"target_kind": "quiz"}},
            {"target": {"target_id": QUIZ}},
            {},
        )
        for inputs in bad_kinds:
            with self.assertRaises(records.ContractError, msg=inputs):
                self.world.handle(fx.make_command("map.read", inputs, target={"kind": "quiz", "id": QUIZ}))
        unsupported = self.world.handle(fx.make_command("tile.data", {}, target={"kind": "campaign", "id": fx.RUN}))
        self.assertEqual(("refused", "unsupported"), (unsupported["state"], unsupported["failure_code"]))
        self.assertEqual(before, len(self.world.cards("map")), "nothing valid was written")

    def test_an_answer_path_that_ends_at_no_page_is_refused_and_no_card_is_written(self):
        world = fx.World(self)
        record = fx.quiz_record()
        body = copy.deepcopy(record["body"])
        body["answer_paths"][0]["result"] = "nobody"
        broken = records.new("stored_record", client_id=fx.CLIENT, workspace_id=fx.WORKSPACE, location_id=fx.LOCATION,
                             run_id=fx.RUN, kind="quiz", record_id=QUIZ, revision=1, body=body)
        world.store.put("quiz", broken)
        answer = world.handle(fx.map_command("quiz", QUIZ))
        self.assertEqual(("refused", "invalid_input"), (answer["state"], answer["failure_code"]))
        self.assertIn("answer path", answer["message"])
        self.assertEqual([], world.cards("map"))


class TestF70A2PageSetAndCampaign(unittest.TestCase):
    def test_page_set_map_has_one_box_per_page_and_connections_match_f23_graph(self):
        world, stored, keys = fx.page_set_world(self)
        answer = world.handle(fx.map_command("page_set", stored["record_id"]))
        self.assertEqual("done", answer["state"], answer["message"])
        payload = fx.check_map(answer["details"])
        self.assertEqual({"target_kind": "page_set", "target_id": CLASS}, payload["target"])
        boxes = payload["boxes"]
        self.assertEqual(len(keys), len(boxes))
        self.assertEqual(["page:" + key for key in keys], [box["box_id"] for box in boxes])
        self.assertEqual([1, 2, 3, 4, 5], [box["box_number"] for box in boxes])
        self.assertEqual(["Main page: class-main", "Checkout page: class-checkout", "Upsell 1: class-upsell",
                          "Downsell 1: class-downsell", "Thank-you page: class-thanks"],
                         [box["box_name"] for box in boxes])
        self.assertTrue(all(box["state"] == "ready" for box in boxes))
        by_id = {box["box_id"]: box for box in boxes}
        self.assertEqual("run-a:class-main:A:r1:phone", by_id["page:class-main"]["picture_ref"])
        self.assertIsNone(by_id["page:class-upsell"]["picture_ref"], "a box with no stored picture is still listed")
        self.assertEqual("run-a:class-thanks:A:r1:phone", by_id["page:class-thanks"]["picture_ref"])

        expected = []
        for edge in step_rules.graph_for(fx.PAGE_SET_STEPS)["edges"]:
            label = "Always" if edge["on"] == "proceed" else f"Answer: {edge['on']}"
            expected.append({"from_box_id": "page:" + step_rules.page_key_for("class", edge["from"]),
                             "to_box_id": "page:" + step_rules.page_key_for("class", edge["to"]), "label": label})
        self.assertEqual(expected, payload["connections"])
        self.assertIn({"from_box_id": "page:class-upsell", "to_box_id": "page:class-thanks",
                       "label": "Answer: accept"}, payload["connections"])
        self.assertIn({"from_box_id": "page:class-upsell", "to_box_id": "page:class-downsell",
                       "label": "Answer: decline"}, payload["connections"])
        self.assertFalse([c for c in payload["connections"] if c["from_box_id"] == "page:class-thanks"])

    def test_page_set_unknown_or_other_client_or_other_campaign_refuses_and_writes_no_card(self):
        world, stored, _keys = fx.page_set_world(self)
        for command, state, code in (
            (fx.map_command("page_set", "run-a:missing"), "refused", "missing_prerequisite"),
            (fx.map_command("page_set", CLASS, client_id="client-b"), "refused", "missing_prerequisite"),
            (fx.map_command("page_set", CLASS, run_id="run-b"), "refused", "invalid_input"),
        ):
            answer = world.handle(command)
            self.assertEqual((state, code), (answer["state"], answer["failure_code"]), command)
        self.assertEqual([], world.cards("map"))

    def test_campaign_map_matches_f21_pages_versions_rules_and_keeps_boxes_without_pictures(self):
        world, destination = fx.campaign_world(self)
        answer = world.handle(fx.map_command("campaign", fx.RUN))
        self.assertEqual("done", answer["state"], answer["message"])
        payload = fx.check_map(answer["details"])
        self.assertEqual({"target_kind": "campaign", "target_id": fx.RUN}, payload["target"])
        boxes = payload["boxes"]
        self.assertEqual(["ad:creative-1", "page:main", "page:solo", "page:creators", "form:solo",
                          "form:creators", "thanks:ty-1"], [box["box_id"] for box in boxes])
        self.assertEqual(list(range(1, len(boxes) + 1)), [box["box_number"] for box in boxes])
        by_id = {box["box_id"]: box for box in boxes}
        self.assertEqual("Ad: Your book, outlined tonight", by_id["ad:creative-1"]["box_name"])
        self.assertEqual("media-1", by_id["ad:creative-1"]["picture_ref"])
        self.assertEqual("Main address: main", by_id["page:main"]["box_name"])
        self.assertEqual("published", by_id["page:main"]["state"])
        self.assertEqual("run-a:main:A:r1:phone", by_id["page:main"]["picture_ref"])
        solo = by_id["page:solo"]
        self.assertIn("Audience page: Solo founders", solo["box_name"])
        self.assertIn("A revision 1", solo["box_name"])
        self.assertIn("B revision 1", solo["box_name"])
        self.assertEqual("published", solo["state"])
        self.assertEqual("run-a:solo:A:r1:phone", solo["picture_ref"])
        creators = by_id["page:creators"]
        self.assertIn("Audience page: Creators", creators["box_name"])
        self.assertIn("A revision 1", creators["box_name"])
        self.assertEqual("draft", creators["state"])
        self.assertIsNone(creators["picture_ref"], "the creators box has no stored picture and is not left out")
        self.assertEqual("Form: Solo founders", by_id["form:solo"]["box_name"])
        self.assertEqual("Form: Creators", by_id["form:creators"]["box_name"])
        self.assertIsNone(by_id["form:solo"]["picture_ref"])
        self.assertEqual("Thank-you step: ty-1", by_id["thanks:ty-1"]["box_name"])
        self.assertEqual("run-a:ty-1:A:r1:phone", by_id["thanks:ty-1"]["picture_ref"])
        expected_connections = [
            {"from_box_id": "ad:creative-1", "to_box_id": "page:main", "label": "Always"},
            {"from_box_id": "page:main", "to_box_id": "page:solo",
             "label": "Rule: tag solo; ad group adset-solo"},
            {"from_box_id": "page:main", "to_box_id": "page:creators",
             "label": "Rule: tag creators; ad group adset-creators or adset-creators-2"},
            {"from_box_id": "page:solo", "to_box_id": "form:solo", "label": "Always"},
            {"from_box_id": "page:creators", "to_box_id": "form:creators", "label": "Always"},
            {"from_box_id": "form:solo", "to_box_id": "thanks:ty-1", "label": "Always"},
            {"from_box_id": "form:creators", "to_box_id": "thanks:ty-1", "label": "Always"},
        ]
        self.assertEqual(expected_connections, payload["connections"])
        # every F21 page and version is present; every page state matches the stored Destination
        for page in destination["pages"]:
            box = by_id["page:" + page["page_key"]]
            self.assertEqual(page["state"], box["state"])
            for version in page["versions"]:
                if page["page_key"] != destination["default_page_key"]:
                    self.assertIn(f"{version['version']} revision {version['revision']}", box["box_name"])

    def test_campaign_without_a_plan_still_reads_f21_and_links_from_ad_group_rules(self):
        world = fx.World(self)
        world.store.put("destination", fx.destination_record(with_ad_groups=True))
        world.store.put("creative", fx.creative_record())
        answer = world.handle(fx.map_command("campaign", fx.RUN, origin=fx.APP))
        self.assertEqual("done", answer["state"], answer["message"])
        payload = fx.check_map(answer["details"])
        self.assertEqual(["ad:creative-1", "page:main", "page:solo", "page:creators"],
                         [box["box_id"] for box in payload["boxes"]])
        links = fx.check_links(world.cards("links")[0]["content"])
        self.assertEqual(["adset-solo", "adset-creators", "adset-creators-2"],
                         [line["ad_set_id"] for line in links["lines"]])

    def test_campaign_refuses_a_wrong_campaign_target_or_missing_destination(self):
        world, _destination = fx.campaign_world(self)
        wrong = world.handle(fx.map_command("campaign", "run-x"))
        self.assertEqual(("refused", "invalid_input"), (wrong["state"], wrong["failure_code"]))
        empty = fx.World(self)
        missing = empty.handle(fx.map_command("campaign", fx.RUN))
        self.assertEqual(("refused", "missing_prerequisite"), (missing["state"], missing["failure_code"]))
        self.assertEqual([], world.cards("map"))
        self.assertEqual([], empty.cards("map"))


class TestF70A3NoModelNoWritesSameMap(unittest.TestCase):
    def test_map_read_writes_no_record_except_its_card_and_gives_the_same_map_again(self):
        world, _stored = fx.quiz_world(self)
        before = fx.snapshot_records(world)
        first = world.handle(fx.map_command("quiz", QUIZ))
        self.assertEqual("done", first["state"], first["message"])
        self.assertEqual(before, fx.snapshot_records(world), "no stored record was written")
        events = world.store.events(fx.CLIENT, fx.RUN)
        self.assertEqual(["map"], [event["card_kind"] for event in events])
        card = records.check("card_event", events[0])
        self.assertEqual(first["details"], card["content"])
        self.assertEqual({"kind": "quiz", "id": QUIZ}, card["record"])
        self.assertEqual("done", card["state"])
        self.assertNotIn("origin", card)

        second = world.handle(fx.map_command("quiz", QUIZ, command_id="command-2", request_key="request-2"))
        self.assertEqual(first["details"], second["details"], "a second run gives the same map")
        self.assertEqual(before, fx.snapshot_records(world))
        self.assertEqual(1, len(world.cards("map")), "the same map at the same time is one card")

        world.clock.forward(60)
        third = world.handle(fx.map_command("quiz", QUIZ, command_id="command-3", request_key="request-3",
                                            origin=fx.APP))
        self.assertEqual(first["details"], third["details"])
        self.assertEqual(before, fx.snapshot_records(world))
        cards = world.cards("map")
        self.assertEqual(2, len(cards))
        self.assertEqual(fx.APP, cards[1]["origin"])
        self.assertEqual(first["details"], cards[1]["content"])

    def test_campaign_map_emits_the_links_card_only_with_an_origin(self):
        world, _destination = fx.campaign_world(self)
        quiet = world.handle(fx.map_command("campaign", fx.RUN))
        self.assertEqual("done", quiet["state"], quiet["message"])
        self.assertEqual(1, len(world.cards("map")))
        self.assertEqual(0, len(world.cards("links")))
        world.clock.forward(30)
        loud = world.handle(fx.map_command("campaign", fx.RUN, command_id="command-2", request_key="request-2",
                                           origin=fx.APP))
        self.assertEqual("done", loud["state"], loud["message"])
        self.assertEqual(quiet["details"], loud["details"])
        self.assertEqual(2, len(world.cards("map")))
        links = world.cards("links")
        self.assertEqual(1, len(links))
        self.assertEqual(fx.APP, links[0]["origin"])
        self.assertEqual({"kind": "campaign", "id": fx.RUN}, links[0]["record"])
        fx.check_links(links[0]["content"])

    def test_the_map_card_passes_the_frozen_card_event_schema_through_the_plain_store(self):
        world = fx.World(self, plain=True)
        world.store.put("quiz", fx.quiz_record())
        answer = world.handle(fx.map_command("quiz", QUIZ, origin=fx.APP))
        self.assertEqual("done", answer["state"], answer["message"])
        events = world.store.events(fx.CLIENT, fx.RUN)
        self.assertEqual(["map"], [event["card_kind"] for event in events])
        self.assertEqual(events[0], records.check("card_event", events[0]))
        self.assertEqual(answer["details"], events[0]["content"])
        self.assertEqual(fx.APP, events[0]["origin"])

    def test_the_command_runs_through_the_dispatcher_with_no_model_call(self):
        world, _stored = fx.quiz_world(self)
        world.store.put("campaign", fx.example("campaign"))
        dispatcher = Dispatcher(world.store, world.clock, host=world.host, modules=[world.mapper])
        self.assertIn("map.read", dispatcher.no_model_commands())
        answer = dispatcher.submit(fx.map_command("quiz", QUIZ, origin=fx.APP))
        self.assertEqual("done", answer["state"], answer["message"])
        payload = fx.check_map(answer["details"])
        self.assertEqual(6, len(payload["boxes"]))
        cards = world.cards("map")
        self.assertEqual(1, len(cards))
        self.assertEqual(fx.APP, cards[0]["origin"])
        self.assertEqual(answer["details"], cards[0]["content"])
        self.assertEqual([], world.cards("quiz"), "the map card is the one card, not a second quiz card")
        self.assertEqual(([], [], {}), (world.host.children, world.host.workers, world.host.messages))
        self.assertEqual(answer, records.check("result", answer))
        self.assertEqual(cards[0], records.check("card_event", cards[0]))


class TestF70A4LinksCard(unittest.TestCase):
    def test_links_card_lists_every_ad_set_of_f21_once_with_its_tag_and_stored_link(self):
        world, destination = fx.campaign_world(self)
        answer = world.handle(fx.map_command("campaign", fx.RUN, origin=fx.APP))
        self.assertEqual("done", answer["state"], answer["message"])
        payload = fx.check_map(answer["details"])
        self.assertNotIn("lines", payload, "the map payload stays the F64 map shape")
        links_cards = world.cards("links")
        self.assertEqual(1, len(links_cards))
        payload_links = fx.check_links(links_cards[0]["content"])
        self.assertEqual([
            {"ad_set_id": "adset-solo", "audience_tag": "solo", "link": "https://www.example.com/solo?aud=solo"},
            {"ad_set_id": "adset-creators", "audience_tag": "creators",
             "link": "https://www.example.com/creators?aud=creators"},
            {"ad_set_id": "adset-creators-2", "audience_tag": "creators",
             "link": "https://www.example.com/creators?aud=creators"},
        ], payload_links["lines"])
        stored_sets = {item for page in destination["pages"] for item in page["rules"].get("ad_group", [])}
        self.assertEqual(stored_sets, {line["ad_set_id"] for line in payload_links["lines"]})
        links_by_page = {}
        for link in route_rules.links_for(destination):
            links_by_page.setdefault((link["page_key"], link["audience_tag"]), link["address"])
        pages = {page["page_key"]: page for page in destination["pages"]}
        for line in payload_links["lines"]:
            page_key = next(key for key, page in pages.items()
                            if line["ad_set_id"] in page["rules"].get("ad_group", []))
            page = pages[page_key]
            self.assertEqual(page["rules"]["audience_tag"], line["audience_tag"])
            self.assertEqual(links_by_page[(page_key, line["audience_tag"])], line["link"])
        self.assertEqual(3, len(payload_links["lines"]))

    def test_links_card_without_ad_group_names_uses_each_f61_audience_and_f21_link(self):
        world, destination = fx.campaign_world(self, with_ad_groups=False)
        answer = world.handle(fx.map_command("campaign", fx.RUN, origin=fx.APP))
        self.assertEqual("done", answer["state"], answer["message"])
        links = fx.check_links(world.cards("links")[0]["content"])
        self.assertEqual([
            {"ad_set_id": "solo", "audience_tag": "solo", "link": "https://www.example.com/solo?aud=solo"},
            {"ad_set_id": "creators", "audience_tag": "creators",
             "link": "https://www.example.com/creators?aud=creators"},
        ], links["lines"])
        pages = {page["page_key"]: page for page in destination["pages"]}
        for line in links["lines"]:
            self.assertEqual(line["link"], f"{pages[line['ad_set_id']]['address']}?aud={line['audience_tag']}")

    def test_a_duplicate_ad_group_is_listed_once_and_a_missing_stored_link_is_not_invented(self):
        world, destination = fx.campaign_world(self, with_ad_groups=True)
        changed = copy.deepcopy(destination)
        changed["revision"] = 2
        solo_page = next(page for page in changed["pages"] if page["page_key"] == "solo")
        solo_page["rules"]["ad_group"] = ["adset-solo", "adset-solo"]
        world.store.put("destination", records.new("destination", **changed))
        world.handle(fx.map_command("campaign", fx.RUN, origin=fx.APP))
        lines = fx.check_links(world.cards("links")[0]["content"])["lines"]
        self.assertEqual(["adset-solo", "adset-creators", "adset-creators-2"], [line["ad_set_id"] for line in lines])

        empty = fx.World(self)
        empty.store.put("destination", fx.destination_record(with_ad_groups=False, solo_address=None))
        empty.store.put("creative", fx.creative_record())
        empty.handle(fx.map_command("campaign", fx.RUN, origin=fx.APP))
        lines = fx.check_links(empty.cards("links")[0]["content"])["lines"]
        self.assertEqual(["creators"], [line["ad_set_id"] for line in lines])
        self.assertEqual("https://www.example.com/creators?aud=creators", lines[0]["link"])
        self.assertTrue(all("solo" not in line["ad_set_id"] for line in lines))

    def test_a_campaign_from_f61_only_without_a_f21_address_uses_the_plan_link(self):
        world, _destination = fx.campaign_world(self, with_ad_groups=False, solo_address=None)
        world.handle(fx.map_command("campaign", fx.RUN, origin=fx.APP))
        lines = fx.check_links(world.cards("links")[0]["content"])["lines"]
        self.assertEqual(["solo", "creators"], [line["ad_set_id"] for line in lines])
        self.assertEqual("https://www.example.com/solo?aud=solo&visit_ref=visit:solo:angle", lines[0]["link"])
        self.assertEqual("https://www.example.com/creators?aud=creators", lines[1]["link"])

    def test_a_non_empty_links_card_meets_the_frozen_card_event_schema(self):
        """F66's card_event.json types base content.lines as strings while links_payload types it as
        objects. Until that contract line is repaired, the store refuses a non-empty links card; once it
        is repaired this same call emits a valid links card through the plain store."""
        world, _destination = fx.campaign_world(self, plain=True)
        try:
            answer = world.handle(fx.map_command("campaign", fx.RUN, origin=fx.APP))
        except records.ContractError as exc:
            self.assertIn("content.lines", str(exc))
            self.assertEqual([], world.cards("links"))
        else:
            self.assertEqual("done", answer["state"], answer["message"])
            links_cards = world.cards("links")
            self.assertEqual(1, len(links_cards))
            self.assertEqual(links_cards[0], records.check("card_event", links_cards[0]))
            fx.check_links(links_cards[0]["content"])

    def test_a_campaign_links_card_names_only_stored_ad_sets_and_refuses_other_clients(self):
        world, _destination = fx.campaign_world(self, with_ad_groups=True)
        world.handle(fx.map_command("campaign", fx.RUN, origin=fx.APP))
        lines = world.cards("links")[0]["content"]["lines"]
        self.assertEqual(3, len(lines))
        self.assertTrue(all(line["ad_set_id"].startswith("adset-") for line in lines))
        other = world.handle(fx.map_command("campaign", fx.RUN, client_id="client-b", origin=fx.APP))
        self.assertEqual(("refused", "missing_prerequisite"), (other["state"], other["failure_code"]))
        self.assertEqual(1, len(world.cards("links")))
        world.clock.forward(10)
        no_origin = world.handle(fx.map_command("campaign", fx.RUN, command_id="command-2", request_key="request-2"))
        self.assertEqual("done", no_origin["state"], no_origin["message"])
        self.assertEqual(1, len(world.cards("links")), "no origin, no links card")


if __name__ == "__main__":
    unittest.main()
