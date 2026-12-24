"""F72-A3: add, remove and reorder each re-check every path; a change that leaves an unmapped answer
or a path with no end is refused and nothing is written."""
from __future__ import annotations

import copy
import os
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import fixtures as fx  # noqa: E402
from ufa.core.contracts import records  # noqa: E402
from ufa.studio.quizview import render as R  # noqa: E402


def files_in(world):
    found = {}
    for root, _dirs, names in os.walk(world.folder):
        for name in names:
            path = os.path.join(root, name)
            found[os.path.relpath(path, world.folder)] = Path(path).read_bytes()
    return found


class TestAddRemoveReorderF72A3(unittest.TestCase):
    def test_add_step_copies_the_neighbours_look_with_marked_placeholder_words_and_checked_paths(self):
        world = fx.World(self)
        payload = world.step_pages(command_id="p1", request_key="rp1")["details"]
        cards_before = len(world.cards())
        old_page = world.page_revision()
        answer = world.quizview.handle(world.step_command("quiz.add_step", "q2", command_id="a1", request_key="ra1"))
        self.assertEqual("done", answer["state"], answer["message"])
        self.assertEqual(answer, records.check("result", answer))
        self.assertEqual((2, 1, True), (answer["details"]["revision"], answer["details"]["undo_point"],
                                        answer["details"]["publish_blocked"]))
        self.assertEqual(3, len(answer["details"]["placeholder_words"]))
        self.assertIn("placeholder words", answer["message"])

        quiz = world.quiz()
        body = quiz["body"]
        self.assertEqual(2, quiz["revision"])
        self.assertEqual(1, body["undo_point"])
        self.assertEqual(["q1", "q2", "q4", "q3"], [q["id"] for q in body["questions"]])
        neighbour = body["questions"][1]
        new_step = body["questions"][2]
        self.assertEqual("q4", new_step["id"])
        self.assertEqual(neighbour["required"], new_step["required"])
        self.assertTrue(new_step["required"])
        self.assertEqual("To be written: new question", new_step["question"])
        self.assertEqual([o["tag"] for o in neighbour["options"]], [o["tag"] for o in new_step["options"]])
        self.assertEqual(["q4a", "q4b"], [o["id"] for o in new_step["options"]])
        for option in new_step["options"]:
            self.assertIn("to be written", option["label"].lower())
        self.assertTrue(body["publish_blocked"])
        self.assertIn("to be written", body["publish_blocked_reason"])
        self.assertEqual(24, body["path_count"])
        self.assertEqual(24, len(body["answer_paths"]))
        self.assertEqual(["q1", "q2", "q4", "q3"], [q["id"] for q in body["answer_table"]["questions"]])
        self.assertEqual(["q1a", "q1b", "q2a", "q2b", "q4a", "q4b", "q3a", "q3b"],
                         [o["id"] for q in body["answer_table"]["questions"] for o in q["options"]])
        self.assertEqual(body["answer_paths"], fx.rules.path_table(body["questions"], body["answer_table"]))
        for row in body["answer_paths"]:
            key, link = fx.rules.resolve_link(body["answer_table"], row["answers"])
            self.assertEqual(row["result"], key)
            self.assertTrue(link.startswith("https://"))
        entries = body["placeholder_words"]
        self.assertTrue(all(entry["step_id"] == "q4" for entry in entries))
        self.assertEqual({"question", "answer"}, {entry["field"] for entry in entries})
        self.assertTrue(all("to be written" in entry["words"].lower() for entry in entries))

        self.assertEqual(old_page["revision"] + 1, body["page_revision"]["revision"])
        page_html = world.host.fetch_file(fx.CLIENT, fx.RUN, body["page_revision"]["html_file"]).decode("utf-8")
        self.assertIn("To be written: new question", page_html)
        self.assertIn("To be written: answer a", page_html)
        self.assertIn("To be written: answer b", page_html)

        cards = world.cards()
        self.assertEqual(cards_before + 1, len(cards))
        card = cards[-1]
        records.check("card_event", card)
        self.assertEqual(("quiz", "blocked"), (card["card_kind"], card["state"]))
        self.assertEqual({"kind": "quiz", "id": world.quiz_id, "revision": 2}, card["record"])
        self.assertTrue(any("placeholder" in line.lower() and "to be written" in line.lower()
                            for line in card["content"]["lines"]))

        payload2 = world.step_pages(command_id="p2", request_key="rp2")["details"]
        R.check_quiz_steps(payload2)
        self.assertEqual(2, payload2["revision"])
        self.assertEqual(["q1", "q2", "q4", "q3"], [step["step_id"] for step in payload2["steps"]])
        self.assertEqual([1, 2, 3, 4], [step["step_number"] for step in payload2["steps"]])
        q4 = payload2["steps"][2]
        self.assertEqual("To be written: new question", q4["step_name"])
        self.assertEqual("run-a:quiz:q4", q4["preview_page"])
        preview = world.preview_file("q4", 2)
        self.assertIn("Question 3 of 4", preview)
        self.assertIn("To be written: new question", preview)
        self.assertIn("To be written: answer a", preview)
        self.assertIn("To be written: answer b", preview)

    def test_add_step_uses_the_neighbour_preview_block_and_copies_an_optional_neighbours_skip_look(self):
        world = fx.World(self)
        payload = world.step_pages(command_id="p1", request_key="rp1")["details"]
        block_id = payload["steps"][2]["block_map"]["blocks"][0]["block_id"]
        answer = world.quizview.handle(world.step_command("quiz.add_step", block_id, command_id="a1",
                                                           request_key="ra1"))
        self.assertEqual("done", answer["state"], answer["message"])
        body = world.quiz()["body"]
        self.assertEqual(["q1", "q2", "q3", "q4"], [q["id"] for q in body["questions"]])
        new_step = body["questions"][3]
        self.assertFalse(new_step["required"])
        preview = world.preview_file("q4", 2)
        self.assertIn('data-skip="q4">Skip this question</button>', preview)
        self.assertTrue(body["publish_blocked"])

    def test_replacing_every_placeholder_word_clears_the_block_and_marks_the_draft_ready_as_a_draft(self):
        world = fx.World(self)
        world.step_pages(command_id="p0", request_key="rp0")
        self.assertEqual("done", world.quizview.handle(
            world.step_command("quiz.add_step", "q2", command_id="a1", request_key="ra1"))["state"])
        payload = world.step_pages(command_id="p1", request_key="rp1")["details"]
        q4_index = 3
        block_id, offset = world.word_spot(payload, q4_index, "To be written: new question")
        first = world.quizview.handle(world.change_command(block_id, offset, "To be written: new question",
                                                           "What is your goal?", command_id="c1", request_key="rc1"))
        self.assertEqual("done", first["state"], first["message"])
        self.assertTrue(world.quiz()["body"]["publish_blocked"])
        self.assertEqual(2, len(world.quiz()["body"]["placeholder_words"]))
        self.assertEqual("blocked", world.cards()[-1]["state"])
        self.assertEqual(3, first["details"]["revision"])

        payload = world.step_pages(command_id="p2", request_key="rp2")["details"]
        block_id, offset = world.word_spot(payload, q4_index, "To be written: answer a", kind="button")
        second = world.quizview.handle(world.change_command(block_id, offset, "To be written: answer a",
                                                            "Grow faster", command_id="c2", request_key="rc2"))
        self.assertEqual("done", second["state"], second["message"])
        self.assertTrue(world.quiz()["body"]["publish_blocked"])
        self.assertEqual(1, len(world.quiz()["body"]["placeholder_words"]))
        self.assertEqual("blocked", world.cards()[-1]["state"])

        payload = world.step_pages(command_id="p3", request_key="rp3")["details"]
        block_id, offset = world.word_spot(payload, q4_index, "To be written: answer b", kind="button")
        third = world.quizview.handle(world.change_command(block_id, offset, "To be written: answer b",
                                                           "Stay steady", command_id="c3", request_key="rc3"))
        self.assertEqual("done", third["state"], third["message"])
        body = world.quiz()["body"]
        self.assertEqual([], body["placeholder_words"])
        self.assertFalse(body["publish_blocked"])
        self.assertIsNone(body["publish_blocked_reason"])
        self.assertFalse(third["details"]["publish_blocked"])
        self.assertEqual("draft", world.cards()[-1]["state"])
        self.assertNotIn("placeholder", third["message"].lower())
        self.assertNotIn("to be written", world.preview_file("q4", 5).lower())

    def test_remove_step_updates_the_paths_and_refuses_to_remove_the_last_step(self):
        world = fx.World(self)
        world.step_pages(command_id="p0", request_key="rp0")
        answer = world.quizview.handle(world.step_command("quiz.remove_step", "q2", command_id="rm1",
                                                           request_key="rrm1"))
        self.assertEqual("done", answer["state"], answer["message"])
        body = world.quiz()["body"]
        self.assertEqual(["q1", "q3"], [q["id"] for q in body["questions"]])
        self.assertEqual(6, body["path_count"])
        self.assertEqual(6, len(body["answer_paths"]))
        self.assertEqual(["q1", "q3"], [q["id"] for q in body["answer_table"]["questions"]])
        self.assertEqual(body["answer_paths"], fx.rules.path_table(body["questions"], body["answer_table"]))
        for row in body["answer_paths"]:
            self.assertTrue(fx.rules.resolve_link(body["answer_table"], row["answers"])[1].startswith("https://"))
        payload = world.step_pages(command_id="p1", request_key="rp1")["details"]
        self.assertEqual(["q1", "q3"], [step["step_id"] for step in payload["steps"]])
        self.assertEqual(["Question 1 of 2", "Question 2 of 2"],
                         [f"Question {step['step_number']} of {len(payload['steps'])}" for step in payload["steps"]])
        self.assertIn("Question 2 of 2", world.preview_file("q3", 2))
        page_html = world.host.fetch_file(fx.CLIENT, fx.RUN, body["page_revision"]["html_file"]).decode("utf-8")
        self.assertNotIn("What do you need most right now?", page_html)
        self.assertEqual("draft", world.cards("quiz")[-1]["state"])
        self.assertEqual(1, body["undo_point"])

        single = fx.World(self, questions=[
            {"question": "Which sounds most like you?", "options": [
                {"label": "I work alone", "tag": "solo"}, {"label": "I make videos", "tag": "creators"}]}])
        single.step_pages(command_id="s0", request_key="rs0")
        before = single.snapshot()
        files = files_in(single)
        refused = single.quizview.handle(single.step_command("quiz.remove_step", "q1", command_id="s1",
                                                             request_key="rs1"))
        self.assertEqual(("refused", "invalid_input"), (refused["state"], refused["failure_code"]))
        self.assertIn("at least one step", refused["message"])
        self.assertEqual(before["quiz"], single.quiz())
        self.assertEqual(files, files_in(single))
        unknown = single.quizview.handle(single.step_command("quiz.remove_step", "q9", command_id="s2",
                                                             request_key="rs2"))
        self.assertEqual(("refused", "invalid_input"), (unknown["state"], unknown["failure_code"]))

    def test_move_step_up_and_down_reorders_steps_paths_and_previews_and_refuses_at_the_ends(self):
        world = fx.World(self)
        payload = world.step_pages(command_id="p0", request_key="rp0")["details"]
        up = world.quizview.handle(world.step_command("quiz.move_step_up", "q2", command_id="m1", request_key="rm1"))
        self.assertEqual("done", up["state"], up["message"])
        body = world.quiz()["body"]
        self.assertEqual(2, up["details"]["revision"])
        self.assertEqual(1, body["undo_point"])
        self.assertEqual(["q2", "q1", "q3"], [q["id"] for q in body["questions"]])
        self.assertEqual(["q2", "q1", "q3"], [q["id"] for q in body["answer_table"]["questions"]])
        self.assertEqual(body["answer_paths"], fx.rules.path_table(body["questions"], body["answer_table"]))
        self.assertEqual(["q2a", "q1a", None], body["answer_paths"][0]["answers"])
        self.assertEqual(["q2a", "q1a", "q3a"], body["answer_paths"][1]["answers"])
        payload = world.step_pages(command_id="p1", request_key="rp1")["details"]
        self.assertEqual(["q2", "q1", "q3"], [step["step_id"] for step in payload["steps"]])
        self.assertEqual(["What do you need most right now?", "Which sounds most like you?",
                          "How soon do you want to start?"], [step["step_name"] for step in payload["steps"]])
        self.assertIn("Question 1 of 3", world.preview_file("q2", 2))
        self.assertIn("Question 2 of 3", world.preview_file("q1", 2))
        page_html = world.host.fetch_file(fx.CLIENT, fx.RUN, body["page_revision"]["html_file"]).decode("utf-8")
        self.assertLess(page_html.find("What do you need most right now?"),
                        page_html.find("Which sounds most like you?"))

        down = world.quizview.handle(world.step_command("quiz.move_step_down", "q2", command_id="m2",
                                                         request_key="rm2"))
        self.assertEqual("done", down["state"], down["message"])
        self.assertEqual(["q1", "q2", "q3"], [q["id"] for q in world.quiz()["body"]["questions"]])
        self.assertEqual(3, down["details"]["revision"])

        fresh = fx.World(self)
        fresh.step_pages(command_id="f0", request_key="rf0")
        before = fresh.snapshot()
        files = files_in(fresh)
        first_up = fresh.quizview.handle(fresh.step_command("quiz.move_step_up", "q1", command_id="f1",
                                                             request_key="rf1"))
        self.assertEqual(("refused", "invalid_input"), (first_up["state"], first_up["failure_code"]))
        self.assertIn("first step cannot be moved up", first_up["message"])
        last_down = fresh.quizview.handle(fresh.step_command("quiz.move_step_down", "q3", command_id="f2",
                                                              request_key="rf2"))
        self.assertEqual(("refused", "invalid_input"), (last_down["state"], last_down["failure_code"]))
        self.assertIn("last step cannot be moved down", last_down["message"])
        self.assertEqual(before["quiz"], fresh.quiz())
        self.assertEqual(before["page_revision"], fresh.page_revision())
        self.assertEqual(before["cards"], fresh.cards())
        self.assertEqual(files, files_in(fresh))

    def test_a_change_that_leaves_an_unmapped_answer_is_refused_for_add_remove_and_reorder(self):
        def unmap(body):
            body["questions"][1]["options"][0]["tag"] = None

        def unapproved(body):
            body["questions"][1]["options"][0]["tag"] = "nobody"

        for name, change, words in (("missing", unmap, "not mapped"), ("unapproved", unapproved,
                                                                       "not an approved audience")):
            for action, block_id in (("quiz.add_step", "q1"), ("quiz.remove_step", "q3"),
                                     ("quiz.move_step_up", "q2"), ("quiz.move_step_down", "q1")):
                with self.subTest(case=name, action=action):
                    world = fx.World(self)
                    world.plant_revision(change)
                    before = world.snapshot()
                    files = files_in(world)
                    answer = world.quizview.handle(world.step_command(action, block_id, command_id="x1",
                                                                     request_key="rx1"))
                    self.assertEqual(("refused", "invalid_input"), (answer["state"], answer["failure_code"]),
                                     answer["message"])
                    self.assertIn(words, answer["message"])
                    self.assertEqual(before["quiz"], world.quiz())
                    self.assertEqual(before["page_revision"], world.page_revision())
                    self.assertEqual(before["cards"], world.cards())
                    self.assertEqual(before["notes"], world.store.find(fx.CLIENT, "page_history"))
                    self.assertEqual(before["releases"], world.store.find(fx.CLIENT, "release"))
                    self.assertEqual(files, files_in(world))

    def test_a_change_that_leaves_a_path_with_no_end_is_refused_for_add_remove_and_reorder(self):
        def no_solo_link(body):
            body["result_links"].pop("solo", None)

        def no_default_link(body):
            body["result_links"].pop("default", None)

        def too_many_paths(body):
            questions = []
            for number in range(1, 6):
                options = [{"id": f"q{number}{letter}", "label": f"Answer {letter}", "tag": "solo"}
                           for letter in "abcdefgh"]
                questions.append({"id": f"q{number}", "question": f"Question {number}?", "required": True,
                                  "options": options})
            body["questions"] = questions

        cases = (
            (no_solo_link, "quiz.remove_step", "q3", "no reachable link"),
            (no_default_link, "quiz.add_step", "q1", "no reachable link"),
            (too_many_paths, "quiz.move_step_down", "q1", "answer paths"),
        )
        for change, action, block_id, words in cases:
            with self.subTest(action=action):
                world = fx.World(self)
                world.plant_revision(change)
                before = world.snapshot()
                files = files_in(world)
                answer = world.quizview.handle(world.step_command(action, block_id, command_id="x1",
                                                                 request_key="rx1"))
                self.assertEqual(("refused", "invalid_input"), (answer["state"], answer["failure_code"]),
                                 answer["message"])
                self.assertIn(words, answer["message"])
                self.assertEqual(before["quiz"], world.quiz())
                self.assertEqual(before["page_revision"], world.page_revision())
                self.assertEqual(before["cards"], world.cards())
                self.assertEqual(files, files_in(world))


if __name__ == "__main__":
    unittest.main()
