"""F70-A1 to F70-A4: the funnel map command over F63 quiz drafts, F23 page sets and F61/F21 campaigns.

F70-A1  A saved quiz draft's map has one box per step and one connection per way forward, every path ends
        at an approved audience page or the default, and it equals F63's own records.
F70-A2  For a multi-step page set and for a campaign the boxes and connections match F23's and F21's
        records, and a box with no stored picture is kept with picture_ref null.
F70-A3  The command makes no model call, writes no record except its cards, and gives the same map twice.
F70-A4  A campaign's links card lists every ad set of F21's and F61's records once, with its audience tag
        and its stored link, and invents none.
"""
import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from ufa.core.contracts import records, stand_ins  # noqa: E402
from ufa.journeys.quiz import rules as quiz_rules  # noqa: E402
from ufa.studio.map import FunnelMap  # noqa: E402

CLIENT, RUN, WORKSPACE, LOCATION = "client-a", "run-a", "workspace-a", "location-a"
DOMAIN = "www.example.com"


class MapStore(stand_ins.StoreStandIn):
    """StoreStandIn that also keeps F64's map and links cards (the frozen card kinds land with F66)."""

    def __init__(self, **more):
        super().__init__(**more)
        self.app_cards = []

    def emit(self, event):
        if event.get("event_type") == "card" and event.get("card_kind") in ("map", "links"):
            if not any(e["event_id"] == event["event_id"] for e in self.app_cards):
                self.app_cards.append(copy.deepcopy(event))
            return copy.deepcopy(event)
        return super().emit(event)

    def events(self, client_id, run_id, *, after=None):
        return super().events(client_id, run_id, after=after) + [
            copy.deepcopy(e) for e in self.app_cards
            if (e["client_id"], e["run_id"]) == (client_id, run_id)]


def make_command(inputs, *, action="map.read", number=1, origin=None, run_id=RUN):
    fields = dict(client_id=CLIENT, workspace_id=WORKSPACE, location_id=LOCATION, run_id=run_id,
                  command_id=f"command-{number}", request_key=f"request-{number}", source_channel="chat",
                  principal={"kind": "owner", "id": "owner-1"}, binding_id="binding-a", action=action,
                  target={"kind": "campaign", "id": run_id}, expected_revision=0,
                  inputs=copy.deepcopy(inputs), approval_refs=[])
    if origin is not None:
        fields["origin"] = copy.deepcopy(origin)
    return records.new("command", **fields)


class World:
    def __init__(self):
        self.clock = stand_ins.Clock()
        self.store = MapStore(now=self.clock)
        self.funnel_map = FunnelMap(self.store, now=self.clock)

    def put_record(self, kind, record_id, body, revision=1, run_id=RUN):
        record = records.new("stored_record", client_id=CLIENT, workspace_id=WORKSPACE, location_id=LOCATION,
                             run_id=run_id, kind=kind, record_id=record_id, revision=revision, body=body)
        return self.store.put(kind, record)

    def put_revision(self, page_key, version="A", revision=1, *, pictures=None, form_id=None, page_kind="opt_in"):
        body = records.check_shape("page_revision", {
            "page_key": page_key, "version": version, "page_kind": page_kind, "visitor_temperature": "cold",
            "promise_id": "promise-1",
            "html_file": f"runs/{RUN}/{page_key}/r{revision}.html",
            "paste_ready_file": f"runs/{RUN}/{page_key}/r{revision}-paste.html",
            "pictures": pictures or [], "copy_revision": 1, "creative_ids": [], "form_id": form_id,
            "scripts": [], "destination_id": None, "design_system": 1, "design_record": None,
            "look_receipt": None, "version_b": None, "undo_point": None, "needs_look": False})
        return self.put_record("page_revision", f"{RUN}:{page_key}:{version}", body, revision=revision)

    def read(self, target, *, number=1, origin=None, state="done"):
        result = self.funnel_map.handle(make_command({"target": target}, number=number, origin=origin))
        if state is not None:
            assert result["state"] == state, result["message"]
        return result

    def seed_quiz(self):
        body = {
            "schema_version": "1.0", "page_key": "quiz-page", "version": "A", "title": "Which page is right?",
            "intro": None,
            "questions": [
                {"id": "q1", "question": "Which sounds most like you?", "required": True, "options": [
                    {"id": "q1a", "label": "I work alone", "tag": "solo"},
                    {"id": "q1b", "label": "I make videos", "tag": "creators"}]},
                {"id": "q2", "question": "How soon do you want to start?", "required": False, "options": [
                    {"id": "q2a", "label": "This week", "tag": "creators"},
                    {"id": "q2b", "label": "When I am ready", "tag": "solo"}]},
            ],
            "tie_rule": "highest_total_else_default", "default_key": "default",
            "audiences": [
                {"tag": "solo", "name": "Solo founders", "page_key": "solo",
                 "link": f"https://{DOMAIN}/solo?aud=solo&pick=1"},
                {"tag": "creators", "name": "Creators", "page_key": "creators",
                 "link": f"https://{DOMAIN}/creators?aud=creators&pick=1"}],
            "default": {"page_key": "main", "link": f"https://{DOMAIN}/"},
            "offered": True,
        }
        return self.put_record("quiz", f"{RUN}:quiz", body)

    def seed_page_set(self):
        steps = [("main", "class-main"), ("checkout", "class-checkout"), ("upsell", "class-upsell"),
                 ("downsell", "class-downsell"), ("thank_you", "class-thanks")]
        for step, page_key in steps:
            pictures = [{"view": "phone", "file": f"runs/{RUN}/{page_key}/r1-390.png"}] if step == "main" else []
            self.put_revision(page_key, pictures=pictures)
        body = {"set_key": "class", "style": "signature", "offer_revision": 1,
                "steps": [{"step": step, "page_key": page_key, "revision": 1, "look_status": "passed"}
                          for step, page_key in steps],
                "finished": True, "stopped": False, "prior_release": None, "sale_evidence": {}}
        return self.put_record("page_set", f"{RUN}:class", body)

    def seed_campaign(self):
        self.put_revision("main", form_id="form-1")
        for tag in ("solo", "creators"):
            self.put_revision(tag, pictures=[{"view": "phone", "file": f"runs/{RUN}/{tag}/r1-390.png"}])
            self.put_revision(tag, "B")
        audiences = []
        for tag, name in (("solo", "Solo founders"), ("creators", "Creators")):
            audiences.append({
                "tag": tag, "page_key": tag, "name": name, "angle": name, "button": name,
                "for_whom": f"For {name}.", "reason": "Confirmed by the owner.", "sources": [],
                "page_address": f"https://{DOMAIN}/{tag}",
                "page_revisions": {"A": {"record_id": f"{RUN}:{tag}:A", "revision": 1},
                                   "B": {"record_id": f"{RUN}:{tag}:B", "revision": 1}},
                "question_link": f"https://{DOMAIN}/{tag}?aud={tag}&pick=1"})
        links = []
        for tag in ("solo", "creators"):
            for place in ("meta", "email"):
                links.append({"page_key": tag, "audience_tag": tag, "place": place,
                              "address": f"https://{DOMAIN}/{tag}?aud={tag}&visit_ref=visit:{tag}:angle"})
        plan_body = {
            "schema_version": "1.0", "run_id": RUN, "promise_id": "promise-1", "offer_revision": 1,
            "page_kind": "opt_in", "visitor_temperature": "cold",
            "default_page": {"page_key": "main", "address": f"https://{DOMAIN}/",
                             "page_revision": {"record_id": f"{RUN}:main:A", "revision": 1}},
            "audiences": audiences,
            "destination": {"destination_id": f"{RUN}:destination", "revision": 1,
                            "approved_tags": ["solo", "creators"], "default_page_key": "main"},
            "links": links, "tagged_links": [], "set_up_steps": [],
        }
        plan = self.put_record("page_plan", f"{RUN}:page-plan", plan_body)
        destination = {
            "schema_version": "1.0", "client_id": CLIENT, "workspace_id": WORKSPACE, "location_id": LOCATION,
            "run_id": RUN, "destination_id": f"{RUN}:destination", "revision": 1, "promise_id": "promise-1",
            "target": {"kind": "page", "ref": f"https://{DOMAIN}/"}, "link_version": 1,
            "source_precision": "ad_set",
            "approved_default": {"target": {"kind": "page", "ref": f"https://{DOMAIN}/"}, "approval_id": None},
            "approved_tags": ["solo", "creators"], "default_page_key": "main",
            "pages": [
                {"page_key": "main", "address": f"https://{DOMAIN}/", "rules": {}, "state": "draft",
                 "versions": [{"version": "A", "revision": 1, "page_id": None}]},
                *[{"page_key": tag, "address": f"https://{DOMAIN}/{tag}",
                   "rules": {"audience_tag": tag}, "state": "draft",
                   "versions": [{"version": "A", "revision": 1, "page_id": None},
                                {"version": "B", "revision": 1, "page_id": None}]}
                  for tag in ("solo", "creators")]],
        }
        self.store.put("destination", destination)
        return plan


class QuizMapTest(unittest.TestCase):
    def test_boxes_connections_and_paths_equal_the_quiz_record(self):
        world = World()
        quiz = world.seed_quiz()
        body = quiz["body"]
        result = world.read({"target_kind": "quiz", "target_id": quiz["record_id"]})
        payload = result["details"]
        self.assertEqual({"target_kind": "quiz", "target_id": quiz["record_id"]}, payload["target"])
        names = [box["box_name"] for box in payload["boxes"]]
        self.assertEqual([q["question"] for q in body["questions"]]
                         + [f"Audience page: {a['name']}" for a in body["audiences"]]
                         + ["Default page"], names)
        self.assertEqual(list(range(1, len(names) + 1)), [b["box_number"] for b in payload["boxes"]])
        by_id = {box["box_id"]: box for box in payload["boxes"]}
        connections = payload["connections"]
        # One connection per way forward: each answer of q1, each answer of q2, the skip, the tie/default.
        self.assertEqual(2 + 2 + 1 + 1, len(connections))
        self.assertTrue(all(c["from_box_id"] in by_id and c["to_box_id"] in by_id for c in connections))
        ends = {box["box_id"] for box in payload["boxes"][len(body["questions"]):]}
        # Every answer path of F63 (with its skip) ends at an audience box or the default box.
        table = {"questions": body["questions"], "order": [a["tag"] for a in body["audiences"]],
                 "links": {a["tag"]: a["link"] for a in body["audiences"]} | {"default": body["default"]["link"]},
                 "default_key": "default"}
        for path in quiz_rules.answer_paths(body["questions"]):
            self.assertIn(quiz_rules.resolve_result(table, path),
                          [a["tag"] for a in body["audiences"]] + ["default"])
        last = payload["boxes"][len(body["questions"]) - 1]["box_id"]
        self.assertEqual(ends, {c["to_box_id"] for c in connections if c["from_box_id"] == last})

    def test_unknown_quiz_is_refused_and_stores_nothing(self):
        world = World()
        result = world.read({"target_kind": "quiz", "target_id": "no-such-quiz"}, state="refused")
        self.assertIn("no quiz", result["message"])
        self.assertEqual([], world.store.app_cards)


class PageSetMapTest(unittest.TestCase):
    def test_boxes_match_the_set_and_edges_match_the_route_law(self):
        world = World()
        world.seed_page_set()
        payload = world.read({"target_kind": "page_set", "target_id": "class"})["details"]
        self.assertEqual(["main", "checkout", "upsell", "downsell", "thank_you"],
                         [box["box_name"] for box in payload["boxes"]])
        by_name = {box["box_name"]: box["box_id"] for box in payload["boxes"]}
        edges = {(c["from_box_id"], c["to_box_id"], c["label"]) for c in payload["connections"]}
        self.assertIn((by_name["main"], by_name["checkout"], "Always"), edges)
        self.assertIn((by_name["checkout"], by_name["upsell"], "Always"), edges)
        self.assertIn((by_name["upsell"], by_name["thank_you"], "Accept"), edges)
        self.assertIn((by_name["upsell"], by_name["downsell"], "Decline"), edges)
        self.assertIn((by_name["downsell"], by_name["thank_you"], "Always"), edges)
        # A box with no stored picture is kept and says so; the main page carries its stored picture.
        self.assertIsNone(payload["boxes"][1]["picture_ref"])
        self.assertIsNotNone(payload["boxes"][0]["picture_ref"])


class CampaignMapTest(unittest.TestCase):
    def test_boxes_connections_and_links_match_the_plan_and_destination(self):
        world = World()
        plan = world.seed_campaign()
        origin = {"door": "app", "ref": "studio:chat_demo_1"}
        result = world.read({"target_kind": "campaign", "target_id": RUN}, origin=origin)
        payload = result["details"]
        names = [box["box_name"] for box in payload["boxes"]]
        self.assertEqual("Ad", names[0])
        self.assertIn("main", names)
        self.assertIn("Solo founders (Version A)", names)
        self.assertIn("Solo founders (Version B)", names)
        self.assertIn("Form", names)
        by_name = {box["box_name"]: box["box_id"] for box in payload["boxes"]}
        labelled = {(c["from_box_id"], c["to_box_id"]): c["label"] for c in payload["connections"]}
        self.assertEqual("Always", labelled[(by_name["Ad"], by_name["main"])])
        self.assertEqual("aud=solo", labelled[(by_name["main"], by_name["Solo founders (Version A)"])])
        self.assertEqual("aud=creators", labelled[(by_name["main"], by_name["Creators (Version A)"])])
        self.assertEqual("Always", labelled[(by_name["Solo founders (Version A)"], by_name["Form"])])
        cards = {card["card_kind"]: card for card in world.store.app_cards}
        self.assertEqual(payload, cards["map"]["content"])
        lines = cards["links"]["content"]["lines"]
        stored = {(l["audience_tag"], l["address"]) for l in plan["body"]["links"] if l["place"] == "meta"}
        self.assertEqual(stored, {(line["audience_tag"], line["link"]) for line in lines})
        self.assertEqual(len(lines), len({line["ad_set_id"] for line in lines}))

    def test_without_origin_no_links_card_is_emitted(self):
        world = World()
        world.seed_campaign()
        world.read({"target_kind": "campaign", "target_id": RUN})
        self.assertEqual(["map"], [card["card_kind"] for card in world.store.app_cards])


class ReadOnlyTest(unittest.TestCase):
    def test_second_run_gives_the_same_map_and_writes_only_cards(self):
        world = World()
        world.seed_quiz()
        before = copy.deepcopy(world.store._state["records"])
        first = world.read({"target_kind": "quiz", "target_id": f"{RUN}:quiz"}, number=1)
        second = world.read({"target_kind": "quiz", "target_id": f"{RUN}:quiz"}, number=2)
        self.assertEqual(first["details"], second["details"])
        self.assertEqual(before, world.store._state["records"], "no record was written but the cards")
        self.assertTrue(world.store.app_cards)

    def test_registered_command_needs_no_model(self):
        class FakeDispatcher:
            def __init__(self):
                self.registered = {}

            def register(self, name, inputs, handler, no_model=False):
                self.registered[name] = (inputs, handler, no_model)

        dispatcher = FakeDispatcher()
        FunnelMap(MapStore()).register(dispatcher)
        _inputs, _handler, no_model = dispatcher.registered["map.read"]
        self.assertTrue(no_model)

    def test_bad_target_kind_is_refused_before_reading(self):
        world = World()
        with self.assertRaises(Exception):
            world.funnel_map.handle(make_command({"target": {"target_kind": "nope", "target_id": "x"}}))


if __name__ == "__main__":
    unittest.main()
