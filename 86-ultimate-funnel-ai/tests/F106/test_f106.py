"""F106-A1 to F106-A5 and the F64 app contract: design import from Figma and design link state.

Every test uses saved sample responses (tests/F106/saved/*.json) and in-memory PNG
bytes only; nothing reaches Figma, a model, a provider or a live service.
"""
import copy
import hashlib
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import design_fixtures as fx  # noqa: E402
from ufa.adapters.media.library import Media  # noqa: E402
from ufa.adapters.models import ModelRoutes  # noqa: E402
from ufa.core.contracts import records, stand_ins  # noqa: E402
from ufa.core.contracts.interfaces import Conflict, NoClient  # noqa: E402
from ufa.studio.design_import import (  # noqa: E402
    FigmaClient, FigmaError, LinkError, NOT_BROUGHT, parse_figma_link,
)
from ufa.studio.design_import.design_import import _Budget  # noqa: E402
from ufa.studio.style import PageStyler  # noqa: E402
import ufa.studio.design_import.figma as figma_module  # noqa: E402

EXPECTED_PAYLOAD = {
    "campaign_run_id": "run-a",
    "picture_ref": "media-1",
    "width": 1440,
    "height": 900,
    "text_layers": [
        {"text": "Outline your book in one evening.", "font_size": 48, "font_weight": 700},
        {"text": "Free class on Thursday.", "font_size": 20, "font_weight": 400},
        {"text": "Save your seat.", "font_size": 18, "font_weight": 600},
    ],
    "colours": ["#112233", "#eeeeee"],
    "font_families": ["Example Sans", "Example Serif"],
    "picture_refs": ["media-2", "media-3"],
    "file_key": "demoFileKey",
    "frame_id": "1:2",
    "file_version": "1234567890",
    "not_brought": list(fx.EXPECTED_NOT_BROUGHT),
}
FRAME_CALLS = [("get_file_tree", "demoFileKey", "1:2"), ("get_frame_image", "demoFileKey", "1:2,1:4,1:8"),
               ("get_image_fills", "demoFileKey")]
FRAME_FILES = ["runs/client-a/run-a/design-import/demoFileKey/1-2/frame.png",
               "runs/client-a/run-a/design-import/demoFileKey/1-2/picture-1.png",
               "runs/client-a/run-a/design-import/demoFileKey/1-2/picture-2.png"]
NOT_BROUGHT_PHRASES = ("working layout", "font files", "components", "prototype links", "effects", "hidden layers")


def planted_token():
    """A fake token composed here: the full value never appears in any file or stored output."""
    return "-".join(("figd", "test", "planted", "0" * 8))


class _Reply:
    """A stand-in HTTP response for the urllib transport tests: no socket is opened."""

    def __init__(self, status, headers, body):
        self.status, self.headers, self.body, self.read_sizes = status, dict(headers), body, []

    def getcode(self):
        return self.status

    def read(self, size=-1):
        self.read_sizes.append(size)
        return self.body if size is None or size < 0 else self.body[:size]

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class TestLinksF106A1(unittest.TestCase):
    def test_frame_links_become_one_file_key_and_node_id_and_file_links_have_no_frame(self):
        self.assertEqual({"kind": "frame", "file_key": "demoFileKey", "node_id": "1:2"},
                         parse_figma_link(fx.FRAME_LINK))
        self.assertEqual({"kind": "frame", "file_key": "demoFileKey", "node_id": "1:2"},
                         parse_figma_link(fx.FRAME_LINK_LEGACY))
        self.assertEqual({"kind": "frame", "file_key": "demoFileKey", "node_id": "1:2"},
                         parse_figma_link("https://figma.com/design/demoFileKey/Demo-class-file?node-id=1%3A2"))
        self.assertEqual({"kind": "frame", "file_key": "demoFileKey", "node_id": "1:2"},
                         parse_figma_link("https://www.figma.com/design/demoFileKey/Demo-class-file/?node-id=1-2&p=f"))
        for link in (fx.FILE_LINK, "https://www.figma.com/file/demoFileKey/Demo-class-file",
                     "https://www.figma.com/design/demoFileKey/Demo-class-file?node-id="):
            self.assertEqual({"kind": "file", "file_key": "demoFileKey"}, parse_figma_link(link), link)

    def test_other_links_are_refused_and_nothing_is_called_or_stored(self):
        bad_links = (
            "https://www.figma.com/proto/demoFileKey/Demo-class-file?node-id=1-2",
            "https://www.figma.com/board/demoFileKey/Demo-board",
            "https://www.figma.com/make/demoFileKey/Demo-app",
            "https://www.figma.com/team/12345",
            "https://www.figma.com/design/demoFileKey/Demo?node-id=bad",
            "https://www.figma.com/design/demoFileKey/Demo?node-id=1-2&node-id=3-4",
            "https://www.figma.com/design/",
            "https://www.figma.com/design/demoFileKey/Demo/extra/segment",
            "https://example.com/design/demoFileKey/Demo?node-id=1-2",
            "https://www.figma.com/design/demoFileKey/Demo?node-id=1-2:3",
        )
        for link in bad_links:
            with self.subTest(link=link):
                world = fx.World(self)
                answer = world.handle(fx.import_command(link))
                self.assertEqual("refused", answer["state"])
                self.assertEqual("invalid_input", answer["failure_code"])
                self.assertEqual("never", answer["retry"])
                self.assertTrue(answer["message"] and answer["recovery_action"])
                self.assertEqual([], world.figma.calls)
                self.assertEqual([], world.media.calls)
                self.assertEqual([], fx.design_records(world))
                self.assertEqual([], world.store.events("client-a", "run-a"))
                self.assertEqual([], list(Path(world.folder).iterdir()))
        # an input outside F64's https link shape is a broken command, not a provider refusal
        world = fx.World(self)
        for link in ("not a link", "http://www.figma.com/design/demoFileKey/Demo?node-id=1-2",
                     "https://user:pass@www.figma.com/design/demoFileKey/Demo?node-id=1-2"):
            with self.subTest(broken_link=link):
                with self.assertRaises(records.ContractError):
                    world.handle(fx.import_command(link))
        self.assertEqual([], world.figma.calls)
        # the link reader itself refuses every other shape with a plain reason
        for link in ("http://www.figma.com/design/demoFileKey/Demo?node-id=1-2",
                     "https://user:pass@www.figma.com/design/demoFileKey/Demo?node-id=1-2",
                     "https://www.figma.com/design/demoFileKey/Demo?node-id=bad",
                     "https://example.com/design/demoFileKey/Demo"):
            with self.subTest(reader_link=link):
                with self.assertRaises(LinkError):
                    parse_figma_link(link)


class TestFrameImportF106A1(unittest.TestCase):
    def test_one_frame_stores_one_design_reference_with_everything_from_saved_responses(self):
        world = fx.World(self)
        answer = world.handle(fx.import_command(origin=fx.ORIGIN))
        self.assertEqual("done", answer["state"], answer["message"])
        self.assertEqual(answer, records.check("result", answer))
        payload = answer["details"]
        fx.check_design(payload)
        self.assertEqual(EXPECTED_PAYLOAD, payload)
        self.assertEqual(EXPECTED_PAYLOAD, records.check("result", answer)["details"])
        self.assertEqual(([], "1234567890"), (answer["object_refs"], answer["observed_version"]))
        self.assertEqual(FRAME_FILES[0], answer["evidence"])
        self.assertIn("Imported frame Landing frame (1440 by 900)", answer["message"])
        self.assertIn("3 text layers, 2 colours, 2 fonts and 2 pictures", answer["message"])

        # reading order: top to bottom, then left to right (Subhead and CTA share y=620)
        self.assertEqual(["Outline your book in one evening.", "Free class on Thursday.", "Save your seat."],
                         [layer["text"] for layer in payload["text_layers"]])
        # fill colours most used first: #112233 four times, #eeeeee twice
        self.assertEqual(["#112233", "#eeeeee"], payload["colours"])
        self.assertEqual(["Example Sans", "Example Serif"], payload["font_families"])

        # saved responses only: three Figma API calls on the named frame, plus the signed downloads
        self.assertEqual(FRAME_CALLS, world.figma.calls)
        self.assertEqual(3, world.figma.api_calls)
        self.assertEqual([fx.FRAME_URL, fx.PIC1_URL, fx.PIC2_URL, fx.PIC2_RENDER_URL], world.figma.downloads)
        self.assertEqual(4, len(world.figma.downloads))

        # only the named frame: hidden layers, the other frame and unused/hidden pictures are absent
        dumped = json.dumps([answer, world.store.events("client-a", "run-a"), world.media.calls,
                             [world.store.get("client-a", "design_reference", r["record_id"]) for r in fx.design_records(world)]])
        for absent in ("Do not bring this hidden layer.", "Inside a hidden group.", "Another frame's words.",
                       "Hidden Font", "Other Font", "#ff0000", "#0000ff", "unused", "hiddenRef", "9:9",
                       "other-frame"):
            self.assertNotIn(absent, dumped, absent)

        # one stored design reference, bound to this client and campaign
        stored = fx.design_records(world)
        self.assertEqual(1, len(stored))
        record = stored[0]
        self.assertEqual(("client-a", "workspace-a", "location-a", "run-a", "design_reference", 1),
                         (record["client_id"], record["workspace_id"], record["location_id"], record["run_id"],
                          record["kind"], record["revision"]))
        self.assertTrue(record["record_id"].startswith("design-"))
        self.assertEqual(payload, record["body"])
        self.assertEqual(record, world.imports.design_reference("client-a", record["record_id"]))
        self.assertEqual(record, records.decode("stored_record", records.encode("stored_record", record)))

        # every picture went through F14's media library under this client and campaign
        self.assertEqual(3, len(world.media.calls))
        for number, (command, path, data) in enumerate(zip(world.media.calls, FRAME_FILES,
                                                           (fx.FRAME_PNG, fx.PIC1_PNG, fx.PIC2_PNG)), start=1):
            self.assertEqual(("picture.store", "client-a", "run-a", "workspace-a", "location-a", "binding-a", "chat"),
                             (command["action"], command["client_id"], command["run_id"], command["workspace_id"],
                              command["location_id"], command["binding_id"], command["source_channel"]))
            self.assertEqual({"kind": "owner", "id": "owner-1"}, command["principal"])
            self.assertEqual({"file": path, "sha256": hashlib.sha256(data).hexdigest(),
                              "usage_rights": "Made for this client", "placement": "Page design"},
                             command["inputs"])
            self.assertEqual(data, world.host.fetch_file("client-a", "run-a", path))
            self.assertEqual("picture", command["target"]["kind"])

        # with an origin: exactly one design card, same payload, origin copied unchanged
        cards = fx.all_cards(world)
        self.assertEqual(1, len(cards))
        card = cards[0]
        self.assertEqual(("card", "design", "done", {"kind": "campaign", "id": "run-a"}, fx.ORIGIN),
                         (card["event_type"], card["card_kind"], card["state"], card["record"], card["origin"]))
        self.assertEqual(payload, card["content"])
        self.assertEqual(([], []), (card["pictures"], card["next_actions"]))
        self.assertEqual("Imported design: Landing frame", card["title"])
        self.assertTrue(card["event_id"].startswith("card:"))

    def test_legacy_link_and_encoded_colon_import_the_same_named_frame(self):
        for link in (fx.FRAME_LINK_LEGACY,
                     "https://www.figma.com/design/demoFileKey/Demo-class-file?node-id=1%3A2"):
            with self.subTest(link=link):
                world = fx.World(self)
                answer = world.handle(fx.import_command(link))
                self.assertEqual("done", answer["state"], answer["message"])
                self.assertEqual(FRAME_CALLS, world.figma.calls)
                self.assertEqual(1, len(fx.design_records(world)))

    def test_a_hidden_frame_a_non_frame_node_or_a_missing_node_is_refused_and_stores_nothing(self):
        saved = fx.load_saved()
        cases = []
        text_root = copy.deepcopy(saved)
        text_root["frame_nodes"]["nodes"]["1:2"]["document"]["type"] = "TEXT"
        cases.append(("not a frame", text_root, "refused", "invalid_input", "not a frame"))
        hidden = copy.deepcopy(saved)
        hidden["frame_nodes"]["nodes"]["1:2"]["document"]["visible"] = False
        cases.append(("hidden", hidden, "refused", "invalid_input", "hidden"))
        missing = copy.deepcopy(saved)
        del missing["frame_nodes"]["nodes"]["1:2"]
        cases.append(("missing", missing, "refused", "missing_prerequisite", "no frame"))
        for name, responses, state, code, words in cases:
            with self.subTest(case=name):
                world = fx.World(self, figma=fx.SavedFigma(saved=responses))
                answer = world.handle(fx.import_command(origin=fx.ORIGIN))
                self.assertEqual((state, code), (answer["state"], answer["failure_code"]))
                self.assertIn(words.lower(), answer["message"].lower())
                self.assertEqual(1, world.figma.api_calls, "only the frame tree call is made")
                self.assertEqual([], world.figma.downloads)
                self.assertEqual([], world.media.calls)
                self.assertEqual([], fx.design_records(world))
                self.assertEqual([], fx.all_cards(world))

    def test_a_later_import_makes_a_new_reference_and_a_new_command_gets_its_own(self):
        world = fx.World(self)
        first = world.handle(fx.import_command(command_id="c1", request_key="r1"))
        second = world.handle(fx.import_command(command_id="c2", request_key="r2"))
        self.assertEqual(("done", "done"), (first["state"], second["state"]))
        stored = fx.design_records(world)
        self.assertEqual(2, len(stored))
        self.assertNotEqual(stored[0]["record_id"], stored[1]["record_id"])
        self.assertEqual(("media-1", "media-2", "media-3"),
                         (first["details"]["picture_ref"], *first["details"]["picture_refs"]))
        self.assertEqual(("media-4", "media-5", "media-6"),
                         (second["details"]["picture_ref"], *second["details"]["picture_refs"]))
        self.assertEqual([], fx.all_cards(world), "no origin, no design card")


class TestFileLinkF106A1(unittest.TestCase):
    def test_file_link_returns_top_frames_and_stores_nothing(self):
        world = fx.World(self)
        answer = world.handle(fx.import_command(fx.FILE_LINK, origin=fx.ORIGIN))
        self.assertEqual("done", answer["state"], answer["message"])
        self.assertEqual(answer, records.check("result", answer))
        self.assertEqual([("list_top_frames", "demoFileKey")], world.figma.calls)
        self.assertEqual(1, world.figma.api_calls)
        self.assertEqual([], world.figma.downloads)
        self.assertEqual([], world.media.calls)
        self.assertEqual({"file_key": "demoFileKey", "frames": [
            {"node_id": "1:2", "name": "Landing frame", "width": 1440, "height": 900},
            {"node_id": "1:20", "name": "Offer frame", "width": 1440, "height": 900},
            {"node_id": "2:1", "name": "Thank-you frame", "width": 1440, "height": 700},
        ]}, answer["details"])
        for words in ("whole file", "3 top frames", "Landing frame", "Offer frame", "Thank-you frame", "1440 by 900"):
            self.assertIn(words, answer["message"])
        self.assertEqual([], fx.design_records(world))
        self.assertEqual([], world.store.events("client-a", "run-a"))
        self.assertEqual([], list(Path(world.folder).iterdir()), "nothing stored, no file kept")


class TestTokenF106A2(unittest.TestCase):
    def test_with_no_token_the_command_answers_not_linked_with_how_to_link_and_makes_no_call(self):
        world = fx.World(self, media=False)
        host = world.host
        client = FigmaClient(lambda: fx.token_from_host(host))
        world.imports.figma = client
        with mock.patch("urllib.request.urlopen", side_effect=AssertionError("a network call was made")) as opened:
            imp = world.handle(fx.import_command())
            state = world.handle(fx.link_state_command())
        self.assertEqual("refused", imp["state"])
        self.assertEqual("missing_prerequisite", imp["failure_code"])
        self.assertEqual("after_owner", imp["retry"])
        self.assertIn("figma is not linked", imp["message"].lower())
        self.assertIn("to link it", imp["message"].lower())
        self.assertIn("Connections", imp["message"])
        self.assertIn("FIGMA_ACCESS_TOKEN", imp["message"])
        self.assertTrue(imp["recovery_action"])
        self.assertEqual("done", state["state"])
        self.assertEqual("not linked", state["message"])
        self.assertEqual({"linked": False}, state["details"])
        self.assertEqual(0, opened.call_count)
        self.assertEqual(0, client.api_calls)
        self.assertEqual([], fx.design_records(world))
        self.assertEqual([], world.store.events("client-a", "run-a"))

    def test_link_state_answers_linked_or_not_linked_only_and_makes_no_call(self):
        token = planted_token()
        world = fx.World(self, token=token, media=False)
        world.imports.figma = FigmaClient(lambda: fx.token_from_host(world.host))
        with mock.patch("urllib.request.urlopen", side_effect=AssertionError("a network call was made")) as opened:
            state = world.handle(fx.link_state_command())
        self.assertEqual("done", state["state"], state["message"])
        self.assertEqual("linked", state["message"])
        self.assertEqual({"linked": True}, state["details"])
        self.assertEqual(0, opened.call_count)
        self.assertEqual([], fx.design_records(world))
        self.assertEqual([], world.store.events("client-a", "run-a"))

        # same with no token: only "not linked"
        bare = fx.World(self, media=False)
        bare.imports.figma = FigmaClient(lambda: fx.token_from_host(bare.host))
        with mock.patch("urllib.request.urlopen", side_effect=AssertionError("a network call was made")) as opened:
            answer = bare.handle(fx.link_state_command())
        self.assertEqual(("done", "not linked", {"linked": False}),
                         (answer["state"], answer["message"], answer["details"]))
        self.assertEqual(0, opened.call_count)

    def test_no_token_value_appears_in_any_record_event_result_media_call_or_test(self):
        token = planted_token()
        world = fx.World(self, token=token)
        http = fx.FakeHttp(fx.api_routes(), token=token)
        world.imports.figma = fx.client_figma(world.host, http, clock=world.clock)
        with mock.patch("urllib.request.urlopen", side_effect=AssertionError("a network call was made")):
            imported = world.handle(fx.import_command(origin=fx.ORIGIN))
            state = world.handle(fx.link_state_command(command_id="c2", request_key="r2"))
        self.assertEqual("done", imported["state"], imported["message"])
        self.assertEqual("linked", state["message"])
        self.assertTrue(all(call["token_matches"] for call in http.calls if call["api_host"]))
        self.assertTrue(all(call["token_present"] for call in http.calls if call["api_host"]))
        self.assertTrue(all(not call["token_present"] for call in http.calls if not call["api_host"]))
        record = fx.design_records(world)[0]
        dumped = json.dumps({
            "imported": imported, "state": state, "record": record,
            "events": world.store.events("client-a", "run-a"), "media": world.media.calls,
            "http": http.calls, "published": world.figma.calls,
        })
        self.assertNotIn(token, dumped)
        self.assertNotIn(token, Path(__file__).read_text(encoding="utf-8"))
        self.assertNotIn(token, Path(fx.__file__).read_text(encoding="utf-8"))

        # an error answer never echoes the token either
        routes = fx.api_routes()
        nodes_url = next(url for url in routes if "/nodes?" in url)
        routes[nodes_url] = (401, {"Content-Type": "application/json"}, b'{"err":"Invalid token"}')
        refused_world = fx.World(self, token=token)
        refused_world.imports.figma = fx.client_figma(refused_world.host, fx.FakeHttp(routes, token=token),
                                                     clock=refused_world.clock)
        refused = refused_world.handle(fx.import_command())
        self.assertEqual(("refused", "not_authorized"), (refused["state"], refused["failure_code"]))
        self.assertNotIn(token, json.dumps(refused))

    def test_a_token_that_disappears_midway_answers_not_linked_and_stores_nothing(self):
        token = planted_token()
        seen = {"n": 0}

        def lookup():
            seen["n"] += 1
            return token if seen["n"] <= 2 else None

        world = fx.World(self, media=True)
        http = fx.FakeHttp(fx.api_routes(), token=token)
        world.imports.figma = FigmaClient(lookup, http=http, now=world.clock)
        answer = world.handle(fx.import_command(origin=fx.ORIGIN))
        self.assertEqual(("refused", "missing_prerequisite", "after_owner"),
                         (answer["state"], answer["failure_code"], answer["retry"]))
        self.assertIn("not linked", answer["message"].lower())
        self.assertEqual(1, len(http.calls), "the frame tree was read; the next call stopped before it was sent")
        self.assertEqual([], world.media.calls)
        self.assertEqual([], fx.design_records(world))
        self.assertEqual([], fx.all_cards(world))
        self.assertNotIn(token, json.dumps(answer))


class TestCallsAndRateLimitF106A3(unittest.TestCase):
    def test_a_frame_import_makes_three_calls_and_a_file_link_one_through_the_real_client(self):
        token = planted_token()
        world = fx.World(self, token=token)
        http = fx.FakeHttp(fx.api_routes(), token=token)
        client = fx.client_figma(world.host, http, clock=world.clock)
        world.imports.figma = client
        with mock.patch("urllib.request.urlopen", side_effect=AssertionError("a network call was made")) as opened:
            answer = world.handle(fx.import_command(origin=fx.ORIGIN))
        self.assertEqual("done", answer["state"], answer["message"])
        self.assertEqual(EXPECTED_PAYLOAD, answer["details"])
        self.assertEqual(0, opened.call_count)
        api = [call for call in http.calls if call["api_host"]]
        downloads = [call for call in http.calls if not call["api_host"]]
        self.assertEqual(3, client.api_calls, "three API calls for one frame import")
        self.assertEqual(3, len(api))
        self.assertEqual([fx.FRAME_URL, fx.PIC1_URL, fx.PIC2_URL, fx.PIC2_RENDER_URL],
                         [call["url"] for call in downloads])
        self.assertEqual(4, client.downloads)
        self.assertEqual(7, len(http.calls))
        self.assertTrue(all("X-Figma-Token" in call["header_names"] for call in api))
        self.assertTrue(all("X-Figma-Token" not in call["header_names"] for call in downloads))
        self.assertEqual(["https://api.figma.com/v1/files/demoFileKey/nodes?ids=1%3A2",
                          "https://api.figma.com/v1/images/demoFileKey?ids=1%3A2%2C1%3A4%2C1%3A8&format=png",
                          "https://api.figma.com/v1/files/demoFileKey/images"], [call["url"] for call in api])
        with mock.patch("urllib.request.urlopen", side_effect=AssertionError("a network call was made")) as opened:
            files = world.handle(fx.import_command(fx.FILE_LINK, command_id="c2", request_key="r2"))
        self.assertEqual("done", files["state"], files["message"])
        self.assertEqual(3, len(files["details"]["frames"]))
        self.assertEqual(4, client.api_calls, "one call for the whole-file list")
        self.assertEqual(4, client.downloads)
        self.assertEqual(8, len(http.calls))
        self.assertEqual(0, opened.call_count)
        # no model, child, worker or message call was made
        self.assertEqual(([], [], {}), (world.host.children, world.host.workers, world.host.messages))

    def test_a_fourth_figma_api_call_is_refused_before_it_is_made(self):
        figma = fx.SavedFigma()
        budget = _Budget(figma, 3)
        budget.get_file_tree("demoFileKey", "1:2")
        budget.get_frame_image("demoFileKey", "1:2")
        budget.get_image_fills("demoFileKey")
        with self.assertRaises(FigmaError) as caught:
            budget.get_frame_image("demoFileKey", "1:2")
        self.assertEqual("too_many", caught.exception.code)
        self.assertEqual(3, budget.api_calls)
        self.assertEqual(3, len(figma.calls))

    def test_rate_limit_is_refused_with_try_again_at_the_time_and_never_loops(self):
        token = planted_token()
        clock = fx.Clock()
        cases = (
            ("first call", lambda routes: {**routes, next(u for u in routes if "/nodes?" in u):
                                           (429, {"Retry-After": "90"}, b'{"err":"Rate limit exceeded"}')},
             "2026-12-22T14:31:30Z", 1),
            ("second call", lambda routes: {**routes, next(u for u in routes if "/images/" in u):
                                            (429, {"Retry-After": "30"}, b'{"err":"Rate limit exceeded"}')},
             "2026-12-22T14:30:30Z", 2),
            ("no header", lambda routes: {**routes, next(u for u in routes if "/nodes?" in u):
                                          (429, {}, b'{"err":"Rate limit exceeded"}')},
             "2026-12-22T14:31:00Z", 1),
        )
        for name, routes_for, when, expected_calls in cases:
            with self.subTest(case=name):
                world = fx.World(self, token=token)
                http = fx.FakeHttp(routes_for(fx.api_routes()), token=token)
                world.imports.figma = FigmaClient(lambda: token, http=http, now=clock)
                answer = world.handle(fx.import_command(origin=fx.ORIGIN))
                self.assertEqual(("refused", "provider_refused", "same_request"),
                                 (answer["state"], answer["failure_code"], answer["retry"]))
                self.assertIn("try again at " + when, answer["message"])
                self.assertIn("Wait until the time given", answer["recovery_action"])
                self.assertEqual(expected_calls, len(http.calls), "never retried or looped")
                self.assertEqual(expected_calls, world.imports.figma.api_calls)
                self.assertEqual([], world.media.calls)
                self.assertEqual([], fx.design_records(world))
                self.assertEqual([], fx.all_cards(world))
                self.assertEqual([], list(Path(world.folder).iterdir()))

    def test_the_real_client_refuses_other_http_answers_without_echoing_anything(self):
        token = planted_token()
        clock = fx.Clock()
        cases = (
            (401, "not_authorized", "refused"),
            (403, "not_authorized", "refused"),
            (404, "missing_prerequisite", "refused"),
            (400, "provider_refused", "refused"),
            (500, "unavailable", "failed"),
        )
        for status, code, state in cases:
            with self.subTest(status=status):
                routes = fx.api_routes()
                nodes_url = next(url for url in routes if "/nodes?" in url)
                routes[nodes_url] = (status, {"Content-Type": "application/json"}, b'{"err":"no"}')
                world = fx.World(self, token=token)
                http = fx.FakeHttp(routes, token=token)
                world.imports.figma = FigmaClient(lambda: token, http=http, now=clock)
                answer = world.handle(fx.import_command())
                self.assertEqual((state, code), (answer["state"], answer["failure_code"]))
                self.assertEqual(1, len(http.calls))
                self.assertEqual([], fx.design_records(world))
                self.assertNotIn(token, json.dumps(answer))
                self.assertTrue(answer["recovery_action"])
        # unreadable JSON is a failed check, not a crash
        routes = fx.api_routes()
        nodes_url = next(url for url in routes if "/nodes?" in url)
        routes[nodes_url] = (200, {}, b"not json")
        world = fx.World(self, token=token)
        world.imports.figma = FigmaClient(lambda: token, http=fx.FakeHttp(routes, token=token), now=clock)
        answer = world.handle(fx.import_command())
        self.assertEqual(("failed", "check_failed"), (answer["state"], answer["failure_code"]))
        self.assertEqual([], fx.design_records(world))

    def test_api_calls_do_not_follow_redirects_and_a_302_is_provider_refused(self):
        self.assertIsNone(figma_module._NoRedirect().redirect_request(
            None, None, 302, "Found", {}, "https://evil.example.com/steal"))
        token = planted_token()
        clock = fx.Clock()
        routes = fx.api_routes()
        nodes_url = next(url for url in routes if "/nodes?" in url)
        routes[nodes_url] = (302, {"Location": "https://evil.example.com/steal"}, b"")
        world = fx.World(self, token=token)
        http = fx.FakeHttp(routes, token=token)
        world.imports.figma = FigmaClient(lambda: token, http=http, now=clock)
        answer = world.handle(fx.import_command())
        self.assertEqual(("refused", "provider_refused"), (answer["state"], answer["failure_code"]))
        self.assertIn("status 302", answer["message"])
        self.assertEqual(1, len(http.calls), "no second request after a redirect")
        self.assertEqual([], fx.design_records(world))

        # the real transport uses the no-redirect opener for token headers, and urlopen for pictures
        reply = _Reply(302, {"Location": "https://evil.example.com/steal"}, b"")
        with mock.patch.object(figma_module._OPENER, "open", return_value=reply) as opened, \
                mock.patch("urllib.request.urlopen", side_effect=AssertionError("urlopen used for an API call")):
            status, headers, body = figma_module._urllib_http(
                "GET", "https://api.figma.com/v1/files/demoFileKey", {"X-Figma-Token": token}, 30)
        self.assertEqual((302, {"Location": "https://evil.example.com/steal"}, b""), (status, headers, body))
        self.assertEqual(1, opened.call_count)
        picture = _Reply(200, {"Content-Type": "image/png"}, fx.PIC1_PNG)
        with mock.patch("urllib.request.urlopen", return_value=picture) as opened, \
                mock.patch.object(figma_module._OPENER, "open", side_effect=AssertionError("opener used for a picture")):
            self.assertEqual(fx.PIC1_PNG, FigmaClient(lambda: token).download(fx.PIC1_URL))
        self.assertEqual(1, opened.call_count)

    def test_a_picture_answer_over_40_mb_is_refused_as_too_large(self):
        limit = 40 * 1024 * 1024
        reply = _Reply(200, {"Content-Type": "image/png"}, fx.PNG + b"x" * (limit - len(fx.PNG) + 1))
        client = FigmaClient(lambda: planted_token())
        with mock.patch("urllib.request.urlopen", return_value=reply) as opened:
            with self.assertRaises(FigmaError) as caught:
                client.download(fx.PIC2_URL)
        self.assertEqual("check_failed", caught.exception.code)
        self.assertIn("too large", caught.exception.message)
        self.assertEqual([limit + 1], reply.read_sizes)
        self.assertEqual(1, opened.call_count)
        self.assertEqual(0, client.api_calls)
        self.assertEqual(1, client.downloads)

    def test_a_transport_failure_is_unavailable_and_not_retried(self):
        token = planted_token()
        world = fx.World(self, token=token)
        http = fx.FakeHttp(fx.api_routes(), token=token)
        http.routes[next(url for url in http.routes if "/nodes?" in url)] = OSError("connection reset")
        world.imports.figma = FigmaClient(lambda: token, http=http, now=world.clock)
        answer = world.handle(fx.import_command())
        self.assertEqual(("failed", "unavailable", "same_request"),
                         (answer["state"], answer["failure_code"], answer["retry"]))
        self.assertEqual(1, len(http.calls))
        self.assertEqual([], fx.design_records(world))


class TestMediaAndWallF106A4(unittest.TestCase):
    def test_a_jpeg_picture_inside_the_frame_is_stored_as_its_png_render(self):
        world = fx.World(self)
        answer = world.handle(fx.import_command())
        self.assertEqual("done", answer["state"], answer["message"])
        self.assertEqual(3, world.figma.api_calls)
        self.assertEqual(2, len(answer["details"]["picture_refs"]))
        stored = world.host.fetch_file("client-a", "run-a", FRAME_FILES[2])
        self.assertTrue(stored.startswith(fx.PNG), "picture 2 is stored as PNG bytes")
        self.assertEqual(fx.PIC2_PNG, stored)
        self.assertFalse(world.figma.pictures[fx.PIC2_URL].startswith(fx.PNG))
        self.assertEqual([fx.FRAME_URL, fx.PIC1_URL, fx.PIC2_URL, fx.PIC2_RENDER_URL], world.figma.downloads)

        # the stand-in media library refuses JPEG bytes the same way F14 does
        jpeg_file = world.host.keep_file("client-a", "run-a", "runs/client-a/run-a/jpeg-check.jpg", fx.PIC2_JPEG)
        jpeg_command = copy.deepcopy(world.media.calls[0])
        jpeg_command["inputs"].update(file=jpeg_file, sha256=hashlib.sha256(fx.PIC2_JPEG).hexdigest())
        refused = fx.FakeMedia(world.host, world.clock).handle(jpeg_command)
        self.assertEqual(("refused", "invalid_input"), (refused["state"], refused["failure_code"]))
        self.assertIn("is not a PNG picture", refused["message"])

    def test_a_jpeg_picture_with_no_png_render_fails_before_anything_is_stored(self):
        saved = fx.load_saved()
        del saved["frame_image"]["images"]["1:8"]
        world = fx.World(self, figma=fx.SavedFigma(saved=saved))
        answer = world.handle(fx.import_command(origin=fx.ORIGIN))
        self.assertEqual(("failed", "check_failed"), (answer["state"], answer["failure_code"]))
        self.assertIn("Figma gave no PNG picture for one picture inside the frame.", answer["message"])
        self.assertEqual(3, world.figma.api_calls)
        self.assertEqual([fx.FRAME_URL, fx.PIC1_URL, fx.PIC2_URL], world.figma.downloads)
        self.assertEqual([], world.media.calls, "the media library was not called at all")
        self.assertEqual([], fx.design_records(world))
        self.assertEqual([], fx.all_cards(world))
        self.assertEqual([], list(Path(world.folder).iterdir()))

    def test_every_picture_must_go_into_f14s_media_library_or_nothing_is_stored(self):
        missing = fx.World(self, media=False)
        answer = missing.handle(fx.import_command())
        self.assertEqual(("refused", "missing_prerequisite"),
                         (answer["state"], answer["failure_code"]))
        self.assertEqual([], missing.figma.calls, "no Figma call when no media library is connected")
        self.assertEqual([], fx.design_records(missing))

        for world_name, state, code, words in (
            ("refuses", "failed", "provider_refused", "Convert & Flow refused"),
            ("bad_answer", "failed", "check_failed", "no usable picture reference"),
        ):
            with self.subTest(case=world_name):
                world = fx.World(self, media_world=world_name)
                answer = world.handle(fx.import_command(origin=fx.ORIGIN))
                self.assertEqual((state, code), (answer["state"], answer["failure_code"]))
                self.assertIn(words, answer["message"])
                self.assertEqual(1, len(world.media.calls), "stopped at the first picture that failed")
                self.assertEqual([], fx.design_records(world))
                self.assertEqual([], fx.all_cards(world))

    def test_only_the_named_frames_pictures_go_into_the_media_library_and_no_other_frame_is_read(self):
        world = fx.World(self)
        answer = world.handle(fx.import_command())
        self.assertEqual("done", answer["state"], answer["message"])
        self.assertEqual(FRAME_CALLS, world.figma.calls)
        self.assertEqual(["demoFileKey"], [call[1] for call in world.figma.calls if call[0] == "get_file_tree"])
        self.assertEqual(["1:2"], [call[2] for call in world.figma.calls if call[0] == "get_file_tree"])
        self.assertEqual([fx.FRAME_URL, fx.PIC1_URL, fx.PIC2_URL, fx.PIC2_RENDER_URL], world.figma.downloads)
        self.assertEqual(FRAME_FILES, [call["inputs"]["file"] for call in world.media.calls])
        self.assertNotIn("https://s3.example.com/other-frame.png", world.figma.downloads)
        self.assertNotIn("https://s3.example.com/unused.png", world.figma.downloads)
        self.assertNotIn("https://s3.example.com/hidden.png", world.figma.downloads)

    def test_a_design_reference_of_another_client_is_never_returned(self):
        world = fx.World(self)
        first = world.handle(fx.import_command(origin=fx.ORIGIN, command_id="a1", request_key="ra1"))
        self.assertEqual("done", first["state"], first["message"])
        record_a = fx.design_records(world, "client-a")[0]
        self.assertEqual(record_a, world.imports.design_reference("client-a", record_a["record_id"]))
        self.assertIsNone(world.imports.design_reference("client-b", record_a["record_id"]))
        self.assertIsNone(world.store.get("client-b", "design_reference", record_a["record_id"]))
        self.assertEqual([], fx.design_records(world, "client-b"))
        with self.assertRaises(NoClient):
            world.imports.design_reference("", record_a["record_id"])

        second = world.handle(fx.import_command(origin=fx.ORIGIN, client_id="client-b", command_id="b1",
                                                request_key="rb1"))
        self.assertEqual("done", second["state"], second["message"])
        record_b = fx.design_records(world, "client-b")[0]
        self.assertNotEqual(record_a["record_id"], record_b["record_id"])
        self.assertEqual(("media-4", "media-5", "media-6"),
                         (second["details"]["picture_ref"], *second["details"]["picture_refs"]))
        self.assertNotIn("media-1", json.dumps(second))
        self.assertIsNone(world.imports.design_reference("client-b", record_a["record_id"]))
        self.assertIsNone(world.imports.design_reference("client-a", record_b["record_id"]))
        self.assertEqual(record_b, world.imports.design_reference("client-b", record_b["record_id"]))
        self.assertEqual(record_a, fx.design_records(world, "client-a")[0])
        self.assertEqual("media-1", world.imports.design_reference("client-a", record_a["record_id"])["body"]["picture_ref"])
        self.assertEqual(1, len(fx.design_cards(world, "client-a")))
        self.assertEqual(1, len(fx.design_cards(world, "client-b")))

    def test_media_commands_carry_this_clients_binding_and_campaign_and_no_live_call(self):
        world = fx.World(self)
        answer = world.handle(fx.import_command(origin=fx.ORIGIN))
        self.assertEqual("done", answer["state"], answer["message"])
        for call in world.media.calls:
            self.assertEqual("picture.store", call["action"])
            self.assertEqual("client-a", call["client_id"])
            self.assertEqual("run-a", call["run_id"])
            self.assertEqual("binding-a", call["binding_id"])
            self.assertEqual("workspace-a", call["workspace_id"])
            self.assertEqual("location-a", call["location_id"])
            self.assertEqual("Made for this client", call["inputs"]["usage_rights"])
            self.assertEqual("Page design", call["inputs"]["placement"])
            self.assertEqual({"kind": "owner", "id": "owner-1"}, call["principal"])
            self.assertNotIn("origin", call)
        self.assertEqual([], world.host.children)
        self.assertEqual([], world.host.workers)
        self.assertEqual({}, world.host.messages)


class TestRealMediaMakesNoModelCallF106A3(unittest.TestCase):
    def test_an_import_through_f14s_real_library_uploads_and_runs_no_reviewer(self):
        """The host has a reviewer and a writer model set: neither is asked, and the uploads still happen."""
        world, scripts = fx.World(self), []

        def child(argv, environment, folder, input_text, timeout_seconds):
            request = json.loads(input_text)
            scripts.append((Path(argv[-1]).name, request.get("model")))
            media_id = f"file-{len(scripts)}"
            return {"exit_code": 0, "error_output": "", "timed_out": False, "output": json.dumps({
                "ok": True, "fileId": media_id, "url": f"https://media.example.com/{media_id}.png", "http": 200,
                "folder": {"id": "folder-1", "mode": "folders"},
                "liveness": {"live": True, "http": 200, "content_type": "image/png", "decodes": True,
                             "sha256": request["sha256"]}})}

        host = stand_ins.OpenClawHostStandIn(world.folder, child=child, skills={6: "skills/06-ghl-install-pages"}, settings={
            fx.TOKEN_SETTING: "saved", "MODEL_API_KEY": "fixture", "GOHIGHLEVEL_API_KEY": "fixture",
            "GOHIGHLEVEL_LOCATION_ID": "location-a"})
        media = Media(host=host, store=world.store, access=stand_ins.ModuleStandIn("access"), models=ModelRoutes(host),
                      now=world.clock)
        imports = fx.DesignImport(world.store, host, world.clock, media=media, figma=world.figma)
        answer = imports.handle(fx.import_command(origin=fx.ORIGIN))
        self.assertEqual([("media_upload.py", None)] * 3, scripts)
        self.assertEqual("done", answer["state"], answer["message"])
        self.assertEqual(("file-1", ["file-2", "file-3"]),
                         (answer["details"]["picture_ref"], answer["details"]["picture_refs"]))

        # an unreviewed reference is never offered as a picture that may go live, and never stands in for a review
        kept = world.store.find("client-a", "media_upload", run_id="run-a")
        self.assertEqual([("reference", "not-reviewed")] * 3,
                         [(record["body"]["state"], record["body"]["checked_by"]) for record in kept])
        with self.assertRaisesRegex(Exception, "not a complete, usable picture"):
            PageStyler(world.store, host, world.clock)._media_picture("client-a", "file-1")
        # the same frame asked for again uses the stored references: no second upload
        again = imports.handle(fx.import_command(command_id="c2", request_key="r2"))
        self.assertEqual(("done", 3), (again["state"], len(scripts)), again["message"])
        ordinary = {**fx.import_command(), "action": "picture.store", "target": {"kind": "picture", "id": "picture-1"},
                    "inputs": {"file": kept[0]["body"]["file"], "sha256": kept[0]["body"]["sha256"],
                               "usage_rights": kept[0]["body"]["usage_rights"], "placement": kept[0]["body"]["placement"]}}
        self.assertNotEqual("done", media.handle(ordinary)["state"])
        self.assertEqual("media_review.py", scripts[-1][0])


class TestNotBroughtAndCardF106A5(unittest.TestCase):
    def test_result_and_card_list_everything_not_brought(self):
        world = fx.World(self)
        answer = world.handle(fx.import_command(origin=fx.ORIGIN))
        self.assertEqual("done", answer["state"], answer["message"])
        self.assertEqual(list(NOT_BROUGHT), answer["details"]["not_brought"])
        self.assertEqual(fx.EXPECTED_NOT_BROUGHT, answer["details"]["not_brought"])
        self.assertIn("Not brought in:", answer["message"])
        for phrase in NOT_BROUGHT_PHRASES:
            self.assertIn(phrase, answer["message"])
        self.assertLessEqual(len(answer["message"]), 300)
        self.assertNotIn("\n", answer["message"])
        card = fx.design_cards(world)[0]
        self.assertEqual(fx.EXPECTED_NOT_BROUGHT, card["content"]["not_brought"])
        self.assertEqual(answer["details"], card["content"])
        stored = fx.design_records(world)[0]
        self.assertEqual(fx.EXPECTED_NOT_BROUGHT, stored["body"]["not_brought"])

    def test_with_an_origin_exactly_one_design_card_is_emitted_and_without_one_none(self):
        world = fx.World(self)
        with_origin = world.handle(fx.import_command(origin=fx.ORIGIN, command_id="c1", request_key="r1"))
        self.assertEqual("done", with_origin["state"], with_origin["message"])
        cards = fx.all_cards(world)
        self.assertEqual(1, len(cards), "exactly one card, even with two pictures inside the frame")
        self.assertEqual("design", cards[0]["card_kind"])
        self.assertEqual(fx.ORIGIN, cards[0]["origin"])
        self.assertEqual(with_origin["details"], cards[0]["content"])

        without_origin = world.handle(fx.import_command(command_id="c2", request_key="r2"))
        self.assertEqual("done", without_origin["state"], without_origin["message"])
        self.assertEqual(1, len(fx.all_cards(world)), "no origin, no design card")
        self.assertEqual(2, len(fx.design_records(world)))
        self.assertEqual(fx.EXPECTED_NOT_BROUGHT, without_origin["details"]["not_brought"])

        third = world.handle(fx.import_command(origin={"door": "chat"}, command_id="c3", request_key="r3"))
        self.assertEqual("done", third["state"], third["message"])
        self.assertEqual(2, len(fx.all_cards(world)))
        self.assertEqual({"door": "chat"}, fx.all_cards(world)[-1]["origin"])

    def test_a_store_that_refuses_the_card_contract_makes_the_import_raise_not_answer_done(self):
        class RefusingStore(fx.DesignStore):
            def emit(self, event):
                if event.get("card_kind") == "design":
                    raise records.ContractError("card_event", [])
                return super().emit(event)

        world = fx.World(self)
        world.store = RefusingStore(host=world.host, now=world.clock)
        world.imports = fx.DesignImport(world.store, world.host, world.clock, media=world.media, figma=world.figma)
        with self.assertRaises(records.ContractError):
            world.handle(fx.import_command(origin=fx.ORIGIN))
        self.assertEqual([], fx.design_records(world))
        self.assertEqual([], fx.all_cards(world))

    def test_design_card_is_stored_through_the_frozen_card_event_contract(self):
        world = fx.World(self)
        world.store = fx.StoreStandIn(host=world.host, now=world.clock)
        world.imports = fx.DesignImport(world.store, world.host, world.clock, media=world.media, figma=world.figma)
        answer = world.handle(fx.import_command(origin=fx.ORIGIN))
        self.assertEqual("done", answer["state"], answer["message"])
        self.assertEqual(EXPECTED_PAYLOAD, answer["details"])
        self.assertEqual(1, len(fx.design_records(world)))
        cards = fx.design_cards(world)
        self.assertEqual(1, len(cards))
        self.assertEqual("design", cards[0]["card_kind"])
        self.assertEqual(EXPECTED_PAYLOAD, cards[0]["content"])


class TestF64ContractAndDispatcher(unittest.TestCase):
    def test_both_commands_register_with_f66s_dispatcher_as_no_model_and_run_through_it(self):
        world = fx.World(self)
        dispatcher = stand_ins.DispatcherStandIn(world.store, now=world.clock)
        world.imports.register(dispatcher)
        for action in world.imports.ACTIONS:
            self.assertIn(action, dispatcher.no_model_commands())
        with self.assertRaises(Conflict):
            world.imports.register(dispatcher)

        answer = dispatcher.submit(fx.import_command(origin=fx.ORIGIN))
        self.assertEqual(answer, records.check("result", answer))
        self.assertEqual("done", answer["state"], answer["message"])
        self.assertEqual(EXPECTED_PAYLOAD, answer["details"])
        self.assertEqual(1, len(fx.design_records(world)))
        self.assertEqual(1, len(fx.design_cards(world)))
        self.assertEqual(3, world.figma.api_calls)
        self.assertEqual(3, len(world.media.calls))

        again = dispatcher.submit(fx.import_command(origin=fx.ORIGIN))
        self.assertEqual(answer, again)
        self.assertEqual(3, world.figma.api_calls, "a repeated request key runs nothing twice")
        self.assertEqual(3, len(world.media.calls))
        self.assertEqual(1, len(fx.design_records(world)))
        self.assertEqual(1, len(fx.design_cards(world)))

        state = dispatcher.submit(fx.link_state_command(command_id="c2", request_key="r2"))
        self.assertEqual(("done", "linked", {"linked": True}), (state["state"], state["message"], state["details"]))
        self.assertEqual(3, world.figma.api_calls)

        before_calls = list(world.figma.calls)
        for broken in (
            ("design.import", {}),
            ("design.import", {"link": "http://example.com/design/x"}),
            ("design.import", {"link": fx.FRAME_LINK, "extra": 1}),
            ("design.link_state", {"extra": 1}),
        ):
            with self.subTest(broken=broken):
                with self.assertRaises(records.ContractError):
                    dispatcher.submit(fx.make_command(broken[0], broken[1]))
                with self.assertRaises(records.ContractError):
                    world.handle(fx.make_command(broken[0], broken[1]))
        self.assertEqual(before_calls, world.figma.calls)
        unknown = dispatcher.submit(fx.make_command("design.explode", {}))
        self.assertEqual(("refused", "unsupported"), (unknown["state"], unknown["failure_code"]))
        direct_unknown = world.handle(fx.make_command("design.explode", {}))
        self.assertEqual(("refused", "unsupported"), (direct_unknown["state"], direct_unknown["failure_code"]))

    def test_direct_handle_refuses_an_unsupported_action_and_writes_nothing(self):
        world = fx.World(self)
        answer = world.handle(fx.make_command("design.explode", {}))
        self.assertEqual(("refused", "unsupported"), (answer["state"], answer["failure_code"]))
        self.assertTrue(answer["message"] and answer["recovery_action"])
        self.assertEqual([], world.figma.calls)
        self.assertEqual([], fx.design_records(world))
        self.assertEqual([], world.store.events("client-a", "run-a"))


if __name__ == "__main__":
    unittest.main()
