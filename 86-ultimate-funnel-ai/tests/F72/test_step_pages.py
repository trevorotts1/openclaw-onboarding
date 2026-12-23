"""F72-A1: every step of a saved quiz draft and its frame renders to a stored preview file with a
block map, and the preview of a step equals what F63's draft says it asks."""
from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import fixtures as fx  # noqa: E402
from ufa.core.contracts import records, validate  # noqa: E402
from ufa.studio.quizview import render as R  # noqa: E402

KIND_TAGS = {"section": ("<section",), "heading": ("<h1", "<h2"), "text": ("<p",), "button": ("<button",)}
ORIGIN = {"door": "app", "ref": "studio:chat-1"}


def section_of(html, screen):
    match = re.search(rf'<section\b[^>]*data-screen="{re.escape(screen)}"[^>]*>.*?</section>', html, re.S)
    assert match is not None, screen
    return match.group(0)


class TestStepPagesF72A1(unittest.TestCase):
    def test_every_step_and_frame_renders_to_a_stored_preview_with_an_exact_block_map(self):
        world = fx.World(self)
        answer = world.step_pages(command_id="c1", request_key="r1")
        self.assertEqual("done", answer["state"], answer["message"])
        self.assertEqual(answer, records.check("result", answer))
        payload = answer["details"]
        R.check_quiz_steps(payload)
        schema, name = validate.resolve("#/$defs/quiz_steps_payload", "card_event.json")
        self.assertEqual([], validate.problems(payload, schema, name, "content"))

        self.assertEqual(world.quiz_id, payload["quiz_id"])
        self.assertEqual(1, payload["revision"])
        self.assertEqual("run-a:quiz:frame", payload["frame"]["frame_page"])
        self.assertEqual("Frame", payload["frame"]["frame_name"])
        self.assertIsNone(payload["frame"]["preview_picture_ref"])
        self.assertEqual(["q1", "q2", "q3"], [step["step_id"] for step in payload["steps"]])
        self.assertEqual([1, 2, 3], [step["step_number"] for step in payload["steps"]])
        self.assertEqual([q["question"] for q in fx.QUESTIONS], [step["step_name"] for step in payload["steps"]])
        self.assertEqual(["run-a:quiz:q1", "run-a:quiz:q2", "run-a:quiz:q3"],
                         [step["preview_page"] for step in payload["steps"]])
        for step in payload["steps"]:
            self.assertIsNone(step["preview_picture_ref"])

        payloads = [payload["frame"]["block_map"]] + [step["block_map"] for step in payload["steps"]]
        for mapping in payloads:
            key = mapping["page"].rsplit(":", 1)[1]
            path = fx.preview_file_path(world.quiz_id, key, payload["revision"])
            html = world.host.fetch_file(fx.CLIENT, fx.RUN, path).decode("utf-8")
            self.assertTrue(html.startswith("<!doctype html>"))
            self.assertEqual(mapping, R.preview_block_map(html, mapping["page"], mapping["revision"], key))
            blocks = mapping["blocks"]
            self.assertTrue(blocks)
            self.assertEqual("section", blocks[0]["kind"])
            self.assertIsNone(blocks[0]["parent_id"])
            ids = [block["block_id"] for block in blocks]
            self.assertEqual(len(ids), len(set(ids)))
            starts = [block["start"] for block in blocks]
            self.assertEqual(sorted(starts), starts)
            for block in blocks:
                self.assertLessEqual(block["end"], len(html))
                self.assertGreaterEqual(block["end"], block["start"])
                cut = html[block["start"]:block["end"]]
                self.assertTrue(cut.startswith(KIND_TAGS[block["kind"]]), (block, cut[:40]))
                if block["kind"] != "section":
                    self.assertEqual(blocks[0]["block_id"], block["parent_id"])
        self.assertEqual([4, 7, 5, 6], [len(mapping["blocks"]) for mapping in payloads])

    def test_the_preview_of_a_step_equals_what_f63s_saved_draft_page_says_it_asks(self):
        world = fx.World(self)
        answer = world.step_pages(command_id="c1", request_key="r1")
        payload = answer["details"]
        stored_page = world.page_revision()
        f63_html = world.host.fetch_file(fx.CLIENT, fx.RUN, stored_page["body"]["html_file"]).decode("utf-8")
        f63_style = re.search(r"<style\b[^>]*>.*?</style>", f63_html, re.S).group(0)
        for index, step in enumerate(payload["steps"]):
            qid = step["step_id"]
            html = world.preview_file(qid, payload["revision"])
            section = section_of(html, qid)
            self.assertIn(f63_style, html)
            self.assertEqual(section_of(f63_html, qid).replace(" hidden>", ">"), section)
            question = fx.QUESTIONS[index]
            self.assertIn(f"Question {index + 1} of 3", section)
            self.assertIn(f'<h2 class="sl-opening-support ufa-quiz-question">{question["question"]}</h2>', section)
            for place, option in enumerate(question["options"]):
                self.assertIn(f'data-question="{qid}" data-option="q{index + 1}{"abcdefgh"[place]}"', section)
                self.assertIn(f'>{option["label"]}</button>', section)
            if question.get("required", True):
                self.assertNotIn("data-skip=", section)
            else:
                self.assertIn(f'data-skip="{qid}">{fx.rules.OPTIONAL_SKIP_LABEL}</button>', section)
        first_section = section_of(world.preview_file("q1", payload["revision"]), "q1")
        self.assertIn(f'<h1 class="sl-opening-headline">{fx.rules.DEFAULT_TITLE}</h1>', first_section)
        self.assertIn(f'<p class="sl-opening-support">{fx.INTRO}</p>', first_section)
        for later in ("q2", "q3"):
            later_section = section_of(world.preview_file(later, payload["revision"]), later)
            self.assertNotIn(fx.rules.DEFAULT_TITLE, later_section)
            self.assertNotIn(fx.INTRO, later_section)
            self.assertNotIn('<h1', later_section)

        frame = world.preview_file("frame", payload["revision"])
        self.assertIn(f63_style, frame)
        self.assertIn("--sl-color-accent: #AA8800;", frame)
        self.assertIn(fx.rules.DEFAULT_TITLE, frame)
        self.assertIn(fx.INTRO, frame)
        self.assertIn("Question 1 of 3", frame)
        self.assertIn('class="sl-opening sl-opening-type ufa-quiz-frame"', frame)

    def test_step_pages_emits_its_quiz_steps_card_once_and_writes_no_draft_revision(self):
        world = fx.World(self)
        before = world.snapshot()
        look_calls = len(world.skill71.calls)
        answer = world.step_pages(command_id="c1", request_key="r1", origin=ORIGIN)
        payload = answer["details"]
        cards = world.cards("quiz_steps")
        self.assertEqual(1, len(cards))
        card = cards[0]
        records.check("card_event", card)
        self.assertEqual(payload, card["content"])
        self.assertEqual("quiz_steps", card["card_kind"])
        self.assertEqual("done", card["state"])
        self.assertEqual({"kind": "quiz", "id": world.quiz_id, "revision": 1}, card["record"])
        self.assertEqual(ORIGIN, card["origin"])
        files = {key: world.preview_file(key, 1) for key in ("frame", "q1", "q2", "q3")}
        after_first = world.snapshot()
        self.assertEqual(len(before["cards"]) + 1, len(world.cards()))
        self.assertEqual(before["quiz"], world.quiz())
        self.assertEqual(before["page_revision"], world.page_revision())

        again = world.step_pages(command_id="c2", request_key="r2", origin=ORIGIN)
        self.assertEqual(payload, again["details"])
        self.assertEqual(1, len(world.cards("quiz_steps")))
        self.assertEqual(files, {key: world.preview_file(key, 1) for key in ("frame", "q1", "q2", "q3")})
        self.assertEqual(after_first["quiz"], world.quiz())
        self.assertEqual(after_first["page_revision"], world.page_revision())
        self.assertEqual(after_first["cards"], world.cards())
        self.assertEqual(after_first["events"], world.store.events(fx.CLIENT, fx.RUN))
        self.assertEqual(before["notes"], world.store.find(fx.CLIENT, "page_history"))
        self.assertEqual(before["releases"], world.store.find(fx.CLIENT, "release"))
        self.assertEqual(look_calls, len(world.skill71.calls))
        self.assertEqual(1, world.look_calls)

    def test_step_pages_refuses_a_stale_wrong_target_or_unknown_draft_and_writes_nothing(self):
        world = fx.World(self)
        world.step_pages(command_id="c1", request_key="r1")
        before = world.snapshot()
        cases = (
            (world.command("quiz.step_pages", revision=2, expected_revision=2, command_id="c2", request_key="r2"),
             "stale_revision"),
            (world.command("quiz.step_pages", revision=1, expected_revision=5, command_id="c3", request_key="r3"),
             "stale_revision"),
            (world.command("quiz.step_pages", page="run-a:other", command_id="c4", request_key="r4"),
             "missing_prerequisite"),
            (world.command("quiz.step_pages", target_kind="campaign", command_id="c5", request_key="r5"),
             "invalid_input"),
            (world.command("quiz.step_pages", client_id="client-b", command_id="c6", request_key="r6"),
             "missing_prerequisite"),
        )
        for command, code in cases:
            with self.subTest(code=code, page=command["inputs"]["page"], client=command["client_id"]):
                answer = world.quizview.handle(command)
                self.assertEqual(("refused", code), (answer["state"], answer["failure_code"]), answer["message"])
                self.assertEqual(answer, records.check("result", answer))
                self.assertTrue(answer["recovery_action"])
        self.assertEqual(before["events"], world.store.events(fx.CLIENT, fx.RUN))
        self.assertEqual(before["quiz"], world.quiz())
        self.assertEqual(before["page_revision"], world.page_revision())

        unknown = world.command("quiz.nope", {"block_id": "q1"}, command_id="c7", request_key="r7")
        refused = world.quizview.handle(unknown)
        self.assertEqual(("refused", "unsupported"), (refused["state"], refused["failure_code"]))
        self.assertEqual(before["events"], world.store.events(fx.CLIENT, fx.RUN))


if __name__ == "__main__":
    unittest.main()
