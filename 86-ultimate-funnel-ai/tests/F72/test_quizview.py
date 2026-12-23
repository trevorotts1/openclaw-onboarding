"""F72-A1 to F72-A4: step previews, word changes, add/remove/reorder with path checks, refusals."""
import copy
import unittest

import fixtures as fx
from ufa.core.contracts import validate
from ufa.journeys.quiz import rules
from ufa.studio.quizview import draft_problems, placeholder_problems, publishing_problems


class QuizViewCase(unittest.TestCase):
    def seed(self, questions=None):
        return fx.World(self, questions=questions)

    def step_pages(self, world, **more):
        answer = world.handle(fx.step_pages_command(**more))
        self.assertEqual(("done", more.get("revision", 1)),
                         (answer["state"], answer["observed_version"]), answer["message"])
        return answer["details"]

    def assert_quiet(self, world):
        self.assertEqual(([], [], {}), (world.host.children, world.host.workers, world.host.messages),
                         "no model call")

    def assert_unchanged(self, world, revision, cards):
        self.assertEqual(revision, world.draft()["revision"])
        self.assertEqual(cards, len(world.cards()))


class TestStepPages(QuizViewCase):
    def test_every_step_and_the_frame_render_to_stored_previews_equal_to_the_draft(self):
        """F72-A1: a stored preview file per step and for the frame, each with its block map."""
        world = self.seed()
        payload = self.step_pages(world)
        self.assertEqual([], validate.problems(
            payload, {"$ref": "#/$defs/quiz_steps_payload"}, "card_event.json"))
        self.assertEqual((fx.QUIZ_ID, 1), (payload["quiz_id"], payload["revision"]))
        self.assertEqual([q["id"] for q in fx.QUESTIONS], [s["step_id"] for s in payload["steps"]])
        self.assertEqual([1, 2, 3], [s["step_number"] for s in payload["steps"]])
        self.assertIsNotNone(payload["frame"]["block_map"]["blocks"])
        for step, question in zip(payload["steps"], world.draft()["body"]["questions"]):
            preview = fx.preview_html(world, payload, step["step_id"])
            self.assertIn(question["question"], preview)
            self.assertIn(f'data-screen="{question["id"]}"', preview)
            self.assertIn(f"Question {step['step_number']} of {len(fx.QUESTIONS)}", preview)
            for option in question["options"]:
                self.assertIn(option["label"], preview)
                self.assertIn(f'data-option="{option["id"]}"', preview)
            for block in step["block_map"]["blocks"]:
                self.assertLess(block["start"], block["end"])
                self.assertTrue(preview[block["start"]:block["end"]].strip())
        frame = fx.preview_html(world, payload, "frame")
        self.assertIn(world.draft()["body"]["title"], frame)
        self.assertIn(world.draft()["body"]["intro"], frame)
        for block in payload["frame"]["block_map"]["blocks"]:
            self.assertTrue(frame[block["start"]:block["end"]].strip())
        cards = world.cards()
        self.assertEqual(1, len(cards))
        self.assertEqual(("quiz_steps", 1), (cards[-1]["card_kind"], cards[-1]["record"]["revision"]))
        self.assert_quiet(world)

    def test_commands_register_no_model(self):
        """Every F72 command declares itself to F66's registry with no model."""
        world = self.seed()
        seen = {}

        class FakeDispatcher:
            def register(self, name, inputs, handler, *, no_model):
                seen[name] = no_model

        world.module.register(FakeDispatcher())
        self.assertEqual(set(world.module.ACTIONS), set(seen))
        self.assertTrue(all(seen.values()))

    def test_stale_and_missing_drafts_are_refused_and_write_no_card(self):
        world = self.seed()
        stale = world.handle(fx.step_pages_command(revision=1, expected_revision=2))
        self.assertEqual(("refused", "stale_revision", 1),
                         (stale["state"], stale["failure_code"], stale["observed_version"]))
        gone = world.handle(fx.make_command("quiz.step_pages", {"page": "run-a:missing", "revision": 1},
                                            target={"kind": "quiz", "id": "run-a:missing"}))
        self.assertEqual(("refused", "missing_prerequisite"), (gone["state"], gone["failure_code"]))
        self.assertEqual([], world.cards())


class TestChangeText(QuizViewCase):
    def test_question_answer_button_and_frame_words_each_write_one_revision_one_card(self):
        """F72-A2: a word change writes a new draft revision with an undo point and one card."""
        world = self.seed()
        payload = self.step_pages(world)

        def change(which, old, new, revision, tag):
            block_id, offset = fx.block_holding(world, payload, which, old)
            before_cards = len(world.cards())
            answer = world.handle(fx.text_command(block_id, offset, old, new, revision=revision,
                                                  command_id=f"cmd-{tag}", request_key=f"req-{tag}"))
            self.assertEqual("done", answer["state"], answer["message"])
            self.assertEqual((revision + 1, revision),
                             (answer["details"]["revision"], answer["details"]["undo_point"]))
            self.assertEqual(before_cards + 1, len(world.cards()), "one card")
            self.assertEqual("quiz_steps", world.cards()[-1]["card_kind"])
            self.assert_quiet(world)
            return answer

        # A question's words.
        change("q2", "need most", "want most", 1, "q")
        self.assertEqual("What do you want most right now?",
                         world.draft()["body"]["questions"][1]["question"])
        payload = self.step_pages(world, revision=2)
        # An answer's words.
        change("q1", "I work alone", "I work solo", 2, "a")
        self.assertEqual("I work solo", world.draft()["body"]["questions"][0]["options"][0]["label"])
        payload = self.step_pages(world, revision=3)
        # A button's words: the optional step's skip button.
        change("q3", "Skip this question", "Skip for now", 3, "b")
        self.assertEqual("Skip for now", world.draft()["body"]["questions"][2]["skip_label"])
        payload = self.step_pages(world, revision=4)
        # A frame word: the frame heading.
        change("frame", "Which page is right for you?", "Which page fits you?", 4, "f")
        self.assertEqual("Which page fits you?", world.draft()["body"]["title"])

        draft = world.draft()
        self.assertEqual(5, draft["revision"])
        self.assertEqual(4, draft["body"]["undo_point"])
        page = world.page_revision()
        self.assertEqual((5, 4), (page["revision"], page["body"]["undo_point"]))
        self.assertEqual([], draft_problems(draft["body"]))
        kept = world.draft(revision=1)
        self.assertEqual("What do you need most right now?", kept["body"]["questions"][1]["question"],
                         "the earlier revision is unchanged")

    def test_mismatched_words_and_stale_revision_write_nothing(self):
        world = self.seed()
        payload = self.step_pages(world)
        block_id, offset = fx.block_holding(world, payload, "q1", "Which sounds most like you?")
        wrong = world.handle(fx.text_command(block_id, offset + 2, "Which sounds most like you?",
                                             "Which sounds like you?", command_id="cmd-w",
                                             request_key="req-w"))
        self.assertEqual("refused", wrong["state"])
        stale = world.handle(fx.text_command(block_id, offset, "Which sounds most like you?",
                                             "Which sounds like you?", revision=1, expected_revision=1,
                                             command_id="cmd-s", request_key="req-s"))
        self.assertEqual("done", stale["state"], stale["message"])
        again = world.handle(fx.text_command(block_id, offset, "Which sounds most like you?",
                                             "Which sounds like you?", revision=1,
                                             command_id="cmd-t", request_key="req-t"))
        self.assertEqual(("refused", "stale_revision", 2),
                         (again["state"], again["failure_code"], again["observed_version"]))
        self.assert_unchanged(world, 2, len(world.cards()))


class TestStructureChanges(QuizViewCase):
    def test_add_step_copies_its_neighbour_marks_placeholders_and_rechecks_paths(self):
        """F72-A3 + F72-A4: add inserts a neighbour-shaped step, paths re-checked, words marked."""
        world = self.seed()
        self.step_pages(world)
        before_cards = len(world.cards())
        answer = world.handle(fx.change_command("quiz.add_step", "q1"))
        self.assertEqual("done", answer["state"], answer["message"])
        self.assertEqual(before_cards + 1, len(world.cards()))
        body = world.draft()["body"]
        self.assertEqual(4, len(body["questions"]))
        fresh = body["questions"][1]
        self.assertEqual("Question to be written", fresh["question"])
        self.assertIn("to be written", fresh["question"])
        self.assertEqual([o["tag"] for o in fx.QUESTIONS[0]["options"]],
                         [o["tag"] for o in fresh["options"]], "the neighbour's mapping is copied")
        self.assertTrue(all("to be written" in o["label"] for o in fresh["options"]))
        self.assertFalse(body["offered"], "placeholder words cannot be offered for publishing")
        self.assertTrue(any("placeholder" in problem for problem in publishing_problems(body)))
        self.assertEqual([], draft_problems(body))
        self.assertEqual(rules.path_count(body["questions"]), body["path_count"])
        payload = self.step_pages(world, revision=2)
        self.assertEqual(4, len(payload["steps"]))
        self.assertIn("to be written", fx.preview_html(world, payload, fresh["id"]))
        self.assert_quiet(world)

    def test_replacing_placeholder_words_makes_the_draft_offerable_again(self):
        world = self.seed()
        self.step_pages(world)
        world.handle(fx.change_command("quiz.add_step", "q1"))
        fresh_id = world.draft()["body"]["questions"][1]["id"]
        payload = self.step_pages(world, revision=2)
        block_id, offset = fx.block_holding(world, payload, fresh_id, "Question to be written")
        answer = world.handle(fx.text_command(block_id, offset, "Question to be written",
                                              "How big is your list?", revision=2,
                                              command_id="cmd-q", request_key="req-q"))
        self.assertEqual("done", answer["state"], answer["message"])
        payload = self.step_pages(world, revision=3)
        for old in ("Answer to be written",):
            block_id, offset = fx.block_holding(world, payload, fresh_id, old)
            answer = world.handle(fx.text_command(block_id, offset, old, "A short one", revision=3,
                                                  command_id="cmd-a1", request_key="req-a1"))
            self.assertEqual("done", answer["state"], answer["message"])
            payload = self.step_pages(world, revision=4)
            block_id, offset = fx.block_holding(world, payload, fresh_id, old)
            answer = world.handle(fx.text_command(block_id, offset, old, "A long one", revision=4,
                                                  command_id="cmd-a2", request_key="req-a2"))
            self.assertEqual("done", answer["state"], answer["message"])
        body = world.draft()["body"]
        self.assertEqual([], placeholder_problems(body))
        self.assertTrue(body["offered"])

    def test_remove_and_reorder_recheck_every_path(self):
        """F72-A3: remove and move each re-check every path; the ends refuse plainly."""
        world = self.seed()
        self.step_pages(world)
        moved = world.handle(fx.change_command("quiz.move_step_up", "q3"))
        self.assertEqual("done", moved["state"], moved["message"])
        self.assertEqual(["q1", "q3", "q2"],
                         [q["id"] for q in world.draft()["body"]["questions"]])
        self.assertEqual([], draft_problems(world.draft()["body"]))
        first_up = world.handle(fx.change_command("quiz.move_step_up", "q1", revision=2,
                                                  command_id="cmd-u", request_key="req-u"))
        self.assertEqual("refused", first_up["state"])
        self.assertIn("first step", first_up["message"])
        removed = world.handle(fx.change_command("quiz.remove_step", "q3", revision=2,
                                                 command_id="cmd-r", request_key="req-r"))
        self.assertEqual("done", removed["state"], removed["message"])
        body = world.draft()["body"]
        self.assertEqual(["q1", "q2"], [q["id"] for q in body["questions"]])
        self.assertEqual(rules.path_count(body["questions"]), body["path_count"])
        for row in body["answer_paths"]:
            self.assertIn(row["result"], body["result_links"])
        last_down = world.handle(fx.change_command("quiz.move_step_down", "q2", revision=3,
                                                   command_id="cmd-d", request_key="req-d"))
        self.assertEqual("refused", last_down["state"])
        self.assertIn("last step", last_down["message"])
        self.assert_unchanged(world, 3, len(world.cards()))
        self.assert_quiet(world)

    def test_removing_the_only_step_is_refused_and_nothing_is_written(self):
        world = self.seed(questions=fx.QUESTIONS[:1])
        self.step_pages(world)
        cards = len(world.cards())
        answer = world.handle(fx.change_command("quiz.remove_step", "q1"))
        self.assertEqual("refused", answer["state"])
        self.assertIn("at least one step", answer["message"])
        self.assert_unchanged(world, 1, cards)

    def test_a_change_leaving_an_unmapped_answer_is_refused_and_nothing_is_written(self):
        """F72-A3: re-checking every path refuses a draft with an answer mapped nowhere."""
        questions = copy.deepcopy(fx.QUESTIONS)
        questions[0]["options"][0]["tag"] = "not-approved"
        world = self.seed(questions=questions)
        self.step_pages(world)
        cards = len(world.cards())
        for action, block_id in (("quiz.remove_step", "q3"), ("quiz.add_step", "q2"),
                                 ("quiz.move_step_down", "q1")):
            answer = world.handle(fx.change_command(action, block_id,
                                                    command_id=f"cmd-{action}", request_key=f"req-{action}"))
            self.assertEqual("refused", answer["state"], action)
            self.assertIn("not mapped", answer["message"], action)
        self.assert_unchanged(world, 1, cards)


class TestRefusals(QuizViewCase):
    def test_a_step_requiring_a_protected_trait_question_is_refused(self):
        """F72-A4: words that would require a protected-trait question are refused, nothing written."""
        world = self.seed()
        payload = self.step_pages(world)
        block_id, offset = fx.block_holding(world, payload, "q1", "Which sounds most like you?")
        cards = len(world.cards())
        answer = world.handle(fx.text_command(block_id, offset, "Which sounds most like you?",
                                              "How old are you?", command_id="cmd-p",
                                              request_key="req-p"))
        self.assertEqual("refused", answer["state"])
        self.assertIn("protected trait", answer["message"])
        self.assert_unchanged(world, 1, cards)
        block_id, offset = fx.block_holding(world, payload, "q1", "I work alone")
        answer = world.handle(fx.text_command(block_id, offset, "I work alone", "I am a woman",
                                              command_id="cmd-p2", request_key="req-p2"))
        self.assertEqual("refused", answer["state"])
        self.assertIn("protected trait", answer["message"])
        self.assert_unchanged(world, 1, cards)
        self.assertEqual([], publishing_problems(world.draft()["body"]))

    def test_placeholder_words_are_marked_and_block_offering(self):
        """F72-A4: placeholder words are marked so the draft cannot be offered for publishing."""
        body = fx.draft_body()
        body["questions"][0]["question"] = "Question to be written"
        self.assertTrue(placeholder_problems(body))
        self.assertTrue(any("placeholder" in p for p in publishing_problems(body)))


if __name__ == "__main__":
    unittest.main()
