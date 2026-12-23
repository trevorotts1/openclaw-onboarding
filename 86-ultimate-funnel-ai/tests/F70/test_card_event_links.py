"""F70R: a non-empty links card validates through the frozen card_event contract and Store.emit."""
import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from ufa.campaign.commands import events  # noqa: E402
from ufa.core.contracts import records, stand_ins, validate  # noqa: E402


def card_event(card_kind="links", content=None, **changes):
    event = {
        "schema_version": records.SCHEMA_VERSION,
        "client_id": "client-a",
        "workspace_id": "workspace-a",
        "location_id": "location-a",
        "run_id": "run-a",
        "event_id": "card:links:run-a",
        "occurred_at": "2026-12-22T14:30:00Z",
        "event_type": "card",
        "card_kind": card_kind,
        "record": {"kind": "campaign", "id": "run-a"},
        "title": "Ad set links",
        "state": "done",
        "pictures": [],
        "content": content if content is not None else {"lines": []},
        "next_actions": [],
    }
    event.update(changes)
    return event


def link_line(ad_set_id="adset-solo", audience_tag="solo", link="https://www.example.com/solo?aud=solo"):
    return {"ad_set_id": ad_set_id, "audience_tag": audience_tag, "link": link}


class TestFrozenCardEventLinksCard(unittest.TestCase):
    def test_a_non_empty_links_card_validates_through_store_emit(self):
        lines = [
            link_line(),
            link_line("adset-creators", "creators", "https://www.example.com/creators?aud=creators"),
        ]
        event = card_event(content={"lines": lines})
        store = stand_ins.StoreStandIn(now=stand_ins.Clock())
        emitted = store.emit(copy.deepcopy(event))
        self.assertEqual(event, emitted)
        self.assertEqual([event], store.events("client-a", "run-a"))
        self.assertEqual(event, records.check("card_event", event))
        self.assertEqual(event, records.decode("card_event", records.encode("card_event", event)))

    def test_a_links_card_with_a_wrong_line_is_still_refused(self):
        good = link_line()
        bad_lines = (
            ["a string line"],
            [{"ad_set_id": "adset-solo", "audience_tag": "solo", "link": "http://www.example.com/solo"}],
            [{"ad_set_id": "adset-solo", "audience_tag": "solo"}],
            [{**good, "extra": "no"}],
        )
        for lines in bad_lines:
            with self.subTest(lines=lines):
                event = card_event(content={"lines": lines})
                store = stand_ins.StoreStandIn(now=stand_ins.Clock())
                with self.assertRaises(records.ContractError):
                    store.emit(event)
                self.assertEqual([], store.events("client-a", "run-a"))
        with self.assertRaises(records.ContractError):
            stand_ins.StoreStandIn(now=stand_ins.Clock()).emit(card_event(content={}))

    def test_phase_one_cards_keep_their_string_lines_and_content_fields(self):
        store = stand_ins.StoreStandIn(now=stand_ins.Clock())
        good = card_event(card_kind="ad", content={"text": "Ready", "lines": ["Ready for you to look at"]})
        self.assertEqual(good, store.emit(copy.deepcopy(good)))
        for content in (
            {"lines": [link_line()]},
            {"lines": ["One"], "extra": "not a phase one content field"},
        ):
            with self.subTest(content=content):
                with self.assertRaises(records.ContractError):
                    stand_ins.StoreStandIn(now=stand_ins.Clock()).emit(card_event(card_kind="ad", content=content))

    def test_phase_one_card_builder_keeps_its_content_fields(self):
        schema = validate.load("card_event.json")
        self.assertEqual({"text", "lines", "audiences", "choices"}, set(schema["properties"]["content"]["properties"]))
        store = stand_ins.StoreStandIn(now=stand_ins.Clock())
        result = {"message": "Done.", "object_refs": [{"kind": "ad_set", "id": "ads-1"}],
                  "details": {"lines": ["Ready for you to look at"]}}
        content, pictures = events._content(store, "client-a", "ad_set", {"kind": "ad_set", "id": "ads-1"}, result)
        self.assertEqual(({"lines": ["Ready for you to look at"]}, []), (content, pictures))


if __name__ == "__main__":
    unittest.main()
