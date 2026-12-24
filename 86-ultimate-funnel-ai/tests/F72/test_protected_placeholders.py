"""F72-A4: a step that would require a question about a protected trait is refused, and placeholder
words are marked so the draft cannot be offered for publishing with them."""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import fixtures as fx  # noqa: E402
from ufa.core.contracts import records  # noqa: E402

QUESTION_1 = "Which sounds most like you?"
ANSWER_1 = "I work alone"
PROTECTED_QUESTIONS = (
    "What is your age?",
    "What is your gender?",
    "What is your race or ethnicity?",
    "What is your religion?",
    "Do you have a disability?",
    "What is your sexual orientation?",
    "What is your country of origin?",
    "Are you married?",
    "Are you a veteran?",
    "Do you have any genetic information?",
)
PROTECTED_ANSWERS = ("I am a woman", "I am a veteran", "I am a senior")


def files_in(world):
    found = {}
    for root, _dirs, names in os.walk(world.folder):
        for name in names:
            path = os.path.join(root, name)
            found[os.path.relpath(path, world.folder)] = Path(path).read_bytes()
    return found


class TestProtectedTraitsF72A4(unittest.TestCase):
    def test_a_word_change_that_makes_a_question_or_answer_about_a_protected_trait_is_refused(self):
        world = fx.World(self)
        payload = world.step_pages(command_id="p1", request_key="rp1")["details"]
        question_block, question_offset = world.word_spot(payload, 1, QUESTION_1)
        answer_block, answer_offset = world.word_spot(payload, 1, ANSWER_1)
        before = world.snapshot()
        files = files_in(world)
        index = 0
        for bad in PROTECTED_QUESTIONS:
            index += 1
            with self.subTest(question=bad):
                command = world.change_command(question_block, question_offset, QUESTION_1, bad,
                                               command_id=f"q{index}", request_key=f"rq{index}")
                answer = world.quizview.handle(command)
                self.assertEqual(("refused", "invalid_input"), (answer["state"], answer["failure_code"]),
                                 answer["message"])
                self.assertIn("protected trait", answer["message"])
                self.assertEqual(answer, records.check("result", answer))
                self.assertEqual(before["quiz"], world.quiz())
                self.assertEqual(before["page_revision"], world.page_revision())
                self.assertEqual(before["cards"], world.cards())
                self.assertEqual(files, files_in(world))
        for bad in PROTECTED_ANSWERS:
            index += 1
            with self.subTest(answer=bad):
                command = world.change_command(answer_block, answer_offset, ANSWER_1, bad,
                                               command_id=f"a{index}", request_key=f"ra{index}")
                answer = world.quizview.handle(command)
                self.assertEqual(("refused", "invalid_input"), (answer["state"], answer["failure_code"]),
                                 answer["message"])
                self.assertIn("protected trait", answer["message"])
                self.assertEqual(before["quiz"], world.quiz())
                self.assertEqual(before["cards"], world.cards())
                self.assertEqual(files, files_in(world))
        self.assertEqual(1, world.quiz()["revision"])

    def test_add_remove_and_reorder_refuse_a_saved_step_about_a_protected_trait_and_write_nothing(self):
        def trait_question(body):
            body["questions"][0]["question"] = "What is your age?"

        def trait_answer(body):
            body["questions"][1]["options"][0]["label"] = "I am a woman"

        for name, change in (("question", trait_question), ("answer", trait_answer)):
            for action, block_id in (("quiz.add_step", "q1"), ("quiz.remove_step", "q3"),
                                     ("quiz.move_step_down", "q1"), ("quiz.move_step_up", "q2")):
                with self.subTest(case=name, action=action):
                    world = fx.World(self)
                    world.plant_revision(change)
                    before = world.snapshot()
                    files = files_in(world)
                    answer = world.quizview.handle(world.step_command(action, block_id, command_id="x1",
                                                                     request_key="rx1"))
                    self.assertEqual(("refused", "invalid_input"), (answer["state"], answer["failure_code"]),
                                     answer["message"])
                    self.assertIn("protected trait", answer["message"])
                    self.assertEqual(before["quiz"], world.quiz())
                    self.assertEqual(before["page_revision"], world.page_revision())
                    self.assertEqual(before["cards"], world.cards())
                    self.assertEqual(before["notes"], world.store.find(fx.CLIENT, "page_history"))
                    self.assertEqual(files, files_in(world))

    def test_a_new_step_starts_with_placeholder_words_marked_to_be_written_and_blocks_publishing(self):
        world = fx.World(self)
        world.step_pages(command_id="p0", request_key="rp0")
        cards_before = len(world.cards())
        answer = world.quizview.handle(world.step_command("quiz.add_step", "q2", command_id="a1",
                                                           request_key="ra1"))
        self.assertEqual("done", answer["state"], answer["message"])
        body = world.quiz()["body"]
        new_step = next(q for q in body["questions"] if q["id"] == "q4")
        self.assertIn("to be written", new_step["question"].lower())
        for option in new_step["options"]:
            self.assertIn("to be written", option["label"].lower())
        entries = body["placeholder_words"]
        self.assertEqual(3, len(entries))
        self.assertEqual({"question", "answer"}, {entry["field"] for entry in entries})
        for entry in entries:
            self.assertIn("to be written", entry["words"].lower())
            self.assertEqual("q4", entry["step_id"])
        self.assertTrue(body["publish_blocked"])
        self.assertIn("to be written", body["publish_blocked_reason"])
        self.assertIn("offered for publishing", body["publish_blocked_reason"])
        card = world.cards()[-1]
        self.assertEqual(cards_before + 1, len(world.cards()))
        self.assertEqual("blocked", card["state"])
        self.assertEqual([], card["next_actions"])
        self.assertTrue(any("cannot be offered for publishing" in line for line in card["content"]["lines"]))
        self.assertTrue(answer["details"]["publish_blocked"])
        self.assertIn("cannot be offered for publishing", answer["message"])
        records.check("card_event", card)

    def test_any_word_marked_to_be_written_blocks_and_replacing_it_clears_the_mark(self):
        world = fx.World(self)
        payload = world.step_pages(command_id="p1", request_key="rp1")["details"]
        block_id, offset = world.word_spot(payload, 1, QUESTION_1)
        marked = world.quizview.handle(world.change_command(block_id, offset, QUESTION_1,
                                                            "To be written: what matters?", command_id="c1",
                                                            request_key="rc1"))
        self.assertEqual("done", marked["state"], marked["message"])
        body = world.quiz()["body"]
        self.assertTrue(body["publish_blocked"])
        self.assertEqual([{"step_id": "q1", "field": "question", "option_id": None,
                           "words": "To be written: what matters?"}], body["placeholder_words"])
        self.assertEqual("blocked", world.cards()[-1]["state"])

        payload = world.step_pages(command_id="p2", request_key="rp2")["details"]
        block_id, offset = world.word_spot(payload, 1, "To be written: what matters?")
        partial = world.quizview.handle(world.change_command(block_id, offset, "To be written: what matters?",
                                                             "To be written: what fits?", command_id="c2",
                                                             request_key="rc2"))
        self.assertEqual("done", partial["state"], partial["message"])
        self.assertTrue(world.quiz()["body"]["publish_blocked"])
        self.assertEqual("To be written: what fits?", world.quiz()["body"]["placeholder_words"][0]["words"])

        payload = world.step_pages(command_id="p3", request_key="rp3")["details"]
        block_id, offset = world.word_spot(payload, 1, "To be written: what fits?")
        cleared = world.quizview.handle(world.change_command(block_id, offset, "To be written: what fits?",
                                                             "What fits you best?", command_id="c3", request_key="rc3"))
        self.assertEqual("done", cleared["state"], cleared["message"])
        body = world.quiz()["body"]
        self.assertEqual([], body["placeholder_words"])
        self.assertFalse(body["publish_blocked"])
        self.assertIsNone(body["publish_blocked_reason"])
        self.assertEqual("draft", world.cards()[-1]["state"])

    def test_removing_the_new_step_clears_its_placeholder_words(self):
        world = fx.World(self)
        world.step_pages(command_id="p0", request_key="rp0")
        self.assertEqual("done", world.quizview.handle(
            world.step_command("quiz.add_step", "q2", command_id="a1", request_key="ra1"))["state"])
        self.assertTrue(world.quiz()["body"]["publish_blocked"])
        removed = world.quizview.handle(world.step_command("quiz.remove_step", "q4", command_id="rm1",
                                                           request_key="rrm1"))
        self.assertEqual("done", removed["state"], removed["message"])
        body = world.quiz()["body"]
        self.assertEqual([], body["placeholder_words"])
        self.assertFalse(body["publish_blocked"])
        self.assertIsNone(body["publish_blocked_reason"])
        self.assertEqual("draft", world.cards()[-1]["state"])
        self.assertEqual(["q1", "q2", "q3"], [q["id"] for q in body["questions"]])


if __name__ == "__main__":
    unittest.main()
