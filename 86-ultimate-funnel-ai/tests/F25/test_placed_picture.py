"""F80-A5: a page the engine placed and never made gets its own pictures, from its stored address only."""
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[1])]

from _world import World  # noqa: E402
from ufa.adapters.skill06 import placed  # noqa: E402
from ufa.core.contracts import contract_tests, records  # noqa: E402


class TestPlacedPicture(unittest.TestCase):
    def setUp(self):
        self.world = World()
        self.addCleanup(self.world.close)

    def place(self, *addresses, revision=1):
        example = contract_tests.example("destination")
        pages = [{**example["pages"][0], "page_key": f"page-{n}", "address": address, "versions": [
            {"version": "A", "revision": 1, "page_id": None}]} for n, address in enumerate(addresses, 1)]
        self.world.store.put("destination", {**example, "revision": revision, "default_page_key": "page-1", "pages": pages})
        return example["destination_id"]

    def take(self, destination_id):
        command = {**contract_tests.command("page.check"), "action": "page.picture",
                   "target": {"kind": "campaign", "id": "run-a"}, "inputs": {"destination_id": destination_id}}
        return records.check("result", placed.take(self.world.module, command, "2026-12-24T09:10:00Z"))

    def visits(self):
        return [request["args"]["address"] for request in self.world.fake.requests if request["op"] == "visit"]

    def kept(self, key="page-1"):
        return self.world.store.get("client-a", placed.KIND, f"run-a:{key}")

    def test_the_pictures_are_kept_under_a_record_that_names_the_page_and_the_time(self):
        result = self.take(self.place("https://www.example.com/solo"))
        self.assertEqual("done", result["state"], result)
        body = self.kept()["body"]
        self.assertEqual(("page-1", "https://www.example.com/solo"), (body["page_key"], body["address"]))
        self.assertRegex(body["taken_at"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
        self.assertEqual(["phone", "desktop"], [picture["view"] for picture in body["pictures"]])
        for picture in body["pictures"]:
            self.assertEqual(f"{picture['view']} of https://www.example.com/solo".encode(),
                             self.world.host.fetch_file("client-a", "run-a", picture["file"]))
        self.assertIsNone(self.world.store.get("client-a", "page_revision", "run-a:page-1:A"), "nobody made this page")
        self.assertEqual([], self.world.host.children[-1]["settings"], "the visitor is handed no key and no sign-in")

        self.take(self.place("https://www.example.com/solo", revision=2))
        self.assertEqual(2, self.kept()["revision"])
        self.assertNotEqual(body["pictures"], self.kept()["body"]["pictures"], "an older picture is not written over")

    def test_a_page_that_does_not_open_is_named_and_the_others_still_get_theirs(self):
        self.world.fake.closed_pages = ("https://www.example.com/gone",)
        result = self.take(self.place("https://www.example.com/gone", "https://example.com/solo", None))
        self.assertEqual("done", result["state"], result)
        self.assertEqual(["page-1"], [page["page_key"] for page in result["details"]["not_opened"]])
        self.assertIn("HTTP 404", result["details"]["not_opened"][0]["reason"])
        self.assertIsNone(self.kept())
        self.assertIsNotNone(self.kept("page-2"))

    def test_an_address_outside_the_rule_is_never_opened(self):
        outside = ("https://www.example.com.evil.test/", "https://evil.test/www.example.com/", "https://www.example.com:8443/",
                   "https://127.0.0.1/", "https://app.convertandflow.com/v2/location/location-a/")
        result = self.take(self.place(*outside))
        self.assertEqual([placed.NOT_OURS] * len(outside), [page["reason"] for page in result["details"]["not_opened"]])
        self.assertEqual([], self.visits())
        self.take(self.place("https://WWW.Example.com", "https://app.convertandflow.com/v2/preview/pg_1", revision=2))
        self.assertEqual(["https://www.example.com/", "https://app.convertandflow.com/v2/preview/pg_1"], self.visits())

    def test_a_page_made_here_is_left_alone(self):
        self.world.seed_page_revision("<p>Made here</p>", page_key="page-1")
        self.take(self.place("https://www.example.com/solo"))
        self.assertEqual([], self.visits())


if __name__ == "__main__":
    unittest.main()
