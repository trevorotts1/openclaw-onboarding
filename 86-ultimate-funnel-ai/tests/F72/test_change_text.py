"""F72-A2: a word change on a question, answer or button writes a new revision of the quiz draft
with an undo point and one card, with no model call."""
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
from ufa.campaign.commands.dispatcher import Dispatcher  # noqa: E402
from ufa.core.contracts import records  # noqa: E402

ORIGIN = {"door": "app", "ref": "studio:chat-1"}
QUESTION_1 = "Which sounds most like you?"
ANSWER_2 = "A simpler plan"
SKIP = fx.rules.OPTIONAL_SKIP_LABEL


def files_in(world):
    found = {}
    for root, _dirs, names in os.walk(world.folder):
        for name in names:
            path = os.path.join(root, name)
            found[os.path.relpath(path, world.folder)] = Path(path).read_bytes()
    return found


class TestChangeWordsF72A2(unittest.TestCase):
    def change(self, world, payload, preview_index, old_words, new_words, *, kind=None, block_match=None, **more):
        block_id, offset = world.word_spot(payload, preview_index, old_words, kind=kind, block_match=block_match)
        command = world.change_command(block_id, offset, old_words, new_words, **more)
        return world.quizview.handle(command), block_id, offset

    def test_a_question_word_change_writes_a_new_draft_revision_undo_point_and_one_card(self):
        world = fx.World(self)
        payload = world.step_pages(command_id="p1", request_key="rp1", origin=ORIGIN)["details"]
        before = world.snapshot()
        files_before = files_in(world)
        look_calls = len(world.skill71.calls)
        old_page_revision = world.page_revision()
        cards_before = len(world.cards())

        answer, block_id, offset = self.change(
            world, payload, 1, QUESTION_1, "What fits you best?", origin=ORIGIN,
            command_id="ct1", request_key="rt1")
        self.assertEqual("done", answer["state"], answer["message"])
        self.assertEqual(answer, records.check("result", answer))
        self.assertEqual(2, answer["details"]["revision"])
        self.assertEqual(1, answer["details"]["undo_point"])
        self.assertEqual(old_page_revision["revision"] + 1, answer["details"]["page_revision"])
        self.assertFalse(answer["details"]["publish_blocked"])
        self.assertEqual([], answer["details"]["placeholder_words"])
        self.assertEqual(world.quiz_id, answer["details"]["quiz"])
        self.assertIn("What fits you best?", answer["message"])
        self.assertEqual({"kind": "page", "id": fx.QUIZ_PAGE, "revision": old_page_revision["revision"] + 1},
                         answer["object_refs"][0])
        self.assertEqual(2, answer["observed_version"])
        self.assertEqual(1, answer["prior_version"])

        quiz = world.quiz()
        self.assertEqual(2, quiz["revision"])
        body = quiz["body"]
        self.assertEqual("What fits you best?", body["questions"][0]["question"])
        self.assertEqual(1, body["undo_point"])
        self.assertEqual([], body["placeholder_words"])
        self.assertFalse(body["publish_blocked"])
        self.assertIsNone(body["publish_blocked_reason"])
        self.assertEqual(old_page_revision["revision"] + 1, body["page_revision"]["revision"])
        self.assertEqual(QUESTION_1, world.quiz(revision=1)["body"]["questions"][0]["question"])

        page = world.page_revision()
        self.assertEqual(old_page_revision["revision"] + 1, page["revision"])
        self.assertEqual(old_page_revision["revision"], page["body"]["undo_point"])
        page_html = world.host.fetch_file(fx.CLIENT, fx.RUN, page["body"]["html_file"]).decode("utf-8")
        self.assertIn("What fits you best?", page_html)
        self.assertNotIn(QUESTION_1, page_html)
        paste = world.host.fetch_file(fx.CLIENT, fx.RUN, page["body"]["paste_ready_file"]).decode("utf-8")
        self.assertIn("What fits you best?", paste)
        old_html = world.host.fetch_file(fx.CLIENT, fx.RUN, old_page_revision["body"]["html_file"]).decode("utf-8")
        self.assertIn(QUESTION_1, old_html)

        note = world.store.get(fx.CLIENT, "page_history", f"{fx.QUIZ_PAGE}:r{page['revision']}")
        self.assertIsNotNone(note)
        self.assertEqual(page["revision"], note["body"]["revision"])
        self.assertEqual("owner_app", note["body"]["by"])
        self.assertEqual("change", note["body"]["change_kind"])
        self.assertIn("What fits you best?", note["body"]["description"])
        release = world.store.find(fx.CLIENT, "release")
        self.assertEqual(1, len(release))
        self.assertEqual((old_page_revision["revision"], page["revision"], "applied"),
                         (release[0]["expected_version"], release[0]["observed_version"], release[0]["state"]))

        cards = world.cards()
        self.assertEqual(cards_before + 1, len(cards))
        card = cards[-1]
        records.check("card_event", card)
        self.assertEqual("quiz", card["card_kind"])
        self.assertEqual({"kind": "quiz", "id": world.quiz_id, "revision": 2}, card["record"])
        self.assertEqual("draft", card["state"])
        self.assertEqual(ORIGIN, card["origin"])
        self.assertTrue(any("Changed words from" in line for line in card["content"]["lines"]))
        self.assertEqual(2, len(world.cards("quiz")))
        self.assertEqual(look_calls, len(world.skill71.calls))
        changed_files = set(files_in(world)) - set(files_before)
        self.assertTrue(any("r2.html" in path for path in changed_files))
        self.assertTrue(any("q1" in path and "r2.html" in path for path in changed_files))
        preview = world.preview_file("q1", 2)
        self.assertIn("What fits you best?", preview)
        self.assertNotIn(QUESTION_1, preview)
        follow = world.step_pages(revision=2, expected_revision=2, command_id="p2", request_key="rp2")
        self.assertEqual("done", follow["state"], follow["message"])
        self.assertEqual(2, follow["details"]["revision"])
        self.assertEqual("What fits you best?", follow["details"]["steps"][0]["step_name"])

    def test_answer_and_button_word_changes_update_the_draft_previews_and_page(self):
        world = fx.World(self)
        payload = world.step_pages(command_id="p1", request_key="rp1")["details"]
        cards_before = len(world.cards())
        answer, _, _ = self.change(world, payload, 2, ANSWER_2, "A simpler path", command_id="ct1", request_key="rt1")
        self.assertEqual("done", answer["state"], answer["message"])
        body = world.quiz()["body"]
        self.assertEqual("A simpler path", body["questions"][1]["options"][0]["label"])
        self.assertEqual("solo", body["questions"][1]["options"][0]["tag"])
        self.assertEqual(2, answer["details"]["revision"])
        self.assertEqual("owner_chat", world.store.get(fx.CLIENT, "page_history",
                                                       f"{fx.QUIZ_PAGE}:r{world.page_revision()['revision']}")["body"]["by"])
        self.assertEqual(cards_before + 1, len(world.cards()))
        self.assertIn("A simpler path", world.preview_file("q2", 2))
        page_html = world.host.fetch_file(fx.CLIENT, fx.RUN, world.page_revision()["body"]["html_file"]).decode("utf-8")
        self.assertIn("A simpler path", page_html)
        self.assertNotIn(ANSWER_2, page_html)

        payload2 = world.step_pages(command_id="p2", request_key="rp2")["details"]
        cards_before = len(world.cards())
        answer, _, _ = self.change(world, payload2, 3, SKIP, "Maybe later", kind="button",
                                   block_match="data-skip", command_id="ct2", request_key="rt2")
        self.assertEqual("done", answer["state"], answer["message"])
        body = world.quiz()["body"]
        self.assertEqual(3, answer["details"]["revision"])
        self.assertEqual("Maybe later", body["skip_label"])
        self.assertEqual(2, body["undo_point"])
        q3 = world.preview_file("q3", 3)
        self.assertIn('data-skip="q3">Maybe later</button>', q3)
        self.assertNotIn(SKIP, q3)
        page_html = world.host.fetch_file(fx.CLIENT, fx.RUN, world.page_revision()["body"]["html_file"]).decode("utf-8")
        self.assertIn('data-skip="q3">Maybe later</button>', page_html)
        self.assertEqual(cards_before + 1, len(world.cards()))

    def test_frame_words_title_and_intro_change_and_every_preview_follows(self):
        world = fx.World(self)
        payload = world.step_pages(command_id="p1", request_key="rp1")["details"]
        answer, _, _ = self.change(world, payload, 0, fx.rules.DEFAULT_TITLE, "Find your plan",
                                   command_id="ct1", request_key="rt1")
        self.assertEqual("done", answer["state"], answer["message"])
        draft = world.quiz()["body"]
        self.assertEqual("Find your plan", draft["title"])
        self.assertEqual(2, answer["details"]["revision"])
        self.assertIsNone(answer["details"]["changed"][0]["step_id"])
        release = world.store.find(fx.CLIENT, "release")[-1]
        self.assertEqual(("frame", "frame"), (release["before"]["component"], release["after"]["component"]))
        self.assertIn("Find your plan", world.preview_file("frame", 2))
        self.assertIn("Find your plan", world.preview_file("q1", 2))
        self.assertNotIn(fx.rules.DEFAULT_TITLE, world.preview_file("frame", 2))
        page_html = world.host.fetch_file(fx.CLIENT, fx.RUN, world.page_revision()["body"]["html_file"]).decode("utf-8")
        self.assertIn("<h1 class=\"sl-opening-headline\">Find your plan</h1>", page_html)

        payload2 = world.step_pages(command_id="p2", request_key="rp2")["details"]
        answer, _, _ = self.change(world, payload2, 0, fx.INTRO, "Three quick questions.", command_id="ct2",
                                   request_key="rt2")
        self.assertEqual("done", answer["state"], answer["message"])
        self.assertEqual("Three quick questions.", world.quiz()["body"]["intro"])
        self.assertEqual(3, answer["details"]["revision"])
        self.assertIn("Three quick questions.", world.preview_file("frame", 3))
        self.assertIn("Three quick questions.", world.preview_file("q1", 3))
        self.assertNotIn(fx.INTRO, world.preview_file("q1", 3))

    def test_a_partial_word_change_splices_only_the_given_words(self):
        world = fx.World(self)
        payload = world.step_pages(command_id="p1", request_key="rp1")["details"]
        answer, _, _ = self.change(world, payload, 1, "sounds", "feels", command_id="ct1", request_key="rt1")
        self.assertEqual("done", answer["state"], answer["message"])
        self.assertEqual("Which feels most like you?", world.quiz()["body"]["questions"][0]["question"])
        self.assertIn("Which feels most like you?", world.preview_file("q1", 2))

    def test_wrong_offset_old_words_markup_stale_or_unchangeable_words_refuse_nothing_written(self):
        world = fx.World(self)
        payload = world.step_pages(command_id="p1", request_key="rp1")["details"]
        block_id, offset = world.word_spot(payload, 1, QUESTION_1)
        text_block_id, text_offset = world.word_spot(payload, 1, "Question 1 of 3", kind="text")
        first = world.change_command(block_id, offset, QUESTION_1, "What fits you best?", command_id="ct1",
                                     request_key="rt1")
        self.assertEqual("done", world.quizview.handle(first)["state"])
        current = "What fits you best?"
        payload2 = world.step_pages(revision=2, expected_revision=2, command_id="p2", request_key="rp2")["details"]
        block_id2, offset2 = world.word_spot(payload2, 1, current)
        question_block2 = next(b for b in payload2["steps"][0]["block_map"]["blocks"] if b["block_id"] == block_id2)
        self.assertEqual(block_id, block_id2)
        self.assertNotEqual(offset, offset2, "changing the question moved the offsets after the head title")
        section_id2 = payload2["steps"][0]["block_map"]["blocks"][0]["block_id"]
        text_block_id2, text_offset2 = world.word_spot(payload2, 1, "Question 1 of 3", kind="text")
        self.assertEqual(text_block_id, text_block_id2)
        before = world.snapshot()
        files_before = files_in(world)
        cases = (
            (world.change_command(block_id2, offset2, QUESTION_1, "Another?", revision=1, expected_revision=1,
                                  command_id="c1", request_key="r1"), "stale_revision", "changed since"),
            (world.change_command(block_id2, offset2, "Not the words here", "Another?", command_id="c2",
                                  request_key="r2"), "invalid_input", "old words"),
            (world.change_command(block_id2, question_block2["end"] + 5, current, "Another?",
                                  command_id="c3", request_key="r3"), "invalid_input", "not inside the block"),
            (world.change_command(block_id2, offset2, current, "<b>Another</b>", command_id="c4", request_key="r4"),
             "invalid_input", "markup"),
            (world.change_command(block_id2, offset2, current, current, command_id="c5", request_key="r5"),
             "invalid_input", "same as the old words"),
            (world.change_command(section_id2, question_block2["start"], "Quiz", "Changed", command_id="c6",
                                  request_key="r6"), "invalid_input", "Only the words"),
            (world.change_command(text_block_id2, text_offset2, "Question 1 of 3", "Question one of three",
                                  command_id="c7", request_key="r7"), "invalid_input", "not a word"),
            (world.change_command("q1_missing", offset2, current, "Another?", command_id="c8", request_key="r8"),
             "invalid_input", "no block with that block id"),
            (world.change_command(block_id2, offset2, current, "", command_id="c9", request_key="r9"),
             "invalid_input", "refused"),
            (world.change_command(block_id2, offset2, current, "x" * 301, command_id="c10", request_key="r10"),
             "invalid_input", "refused"),
        )
        for command, code, words in cases:
            with self.subTest(command=command["command_id"], words=words):
                answer = world.quizview.handle(command)
                self.assertEqual(("refused", code), (answer["state"], answer["failure_code"]), answer["message"])
                self.assertIn(words.lower(), answer["message"].lower())
                self.assertEqual(answer, records.check("result", answer))
                self.assertTrue(answer["recovery_action"])
        self.assertEqual(before["quiz"], world.quiz())
        self.assertEqual(before["page_revision"], world.page_revision())
        self.assertEqual(before["cards"], world.cards())
        self.assertEqual(before["notes"], world.store.find(fx.CLIENT, "page_history"))
        self.assertEqual(before["releases"], world.store.find(fx.CLIENT, "release"))
        self.assertEqual(files_before, files_in(world))

    def test_a_protected_trait_question_answer_or_contact_ask_refuses_and_nothing_is_written(self):
        world = fx.World(self)
        payload = world.step_pages(command_id="p1", request_key="rp1")["details"]
        q1_block, q1_offset = world.word_spot(payload, 1, QUESTION_1)
        a1_block, a1_offset = world.word_spot(payload, 1, "I work alone")
        before = world.snapshot()
        files_before = files_in(world)
        cases = (
            (world.change_command(q1_block, q1_offset, QUESTION_1, "What is your age?", command_id="c1",
                                  request_key="r1"), "protected trait"),
            (world.change_command(q1_block, q1_offset, QUESTION_1, "What is your gender?", command_id="c2",
                                  request_key="r2"), "protected trait"),
            (world.change_command(a1_block, a1_offset, "I work alone", "I am a woman", command_id="c3",
                                  request_key="r3"), "protected trait"),
            (world.change_command(q1_block, q1_offset, QUESTION_1, "What is your email?", command_id="c4",
                                  request_key="r4"), "contact details"),
        )
        for command, words in cases:
            with self.subTest(command=command["command_id"]):
                answer = world.quizview.handle(command)
                self.assertEqual(("refused", "invalid_input"), (answer["state"], answer["failure_code"]), answer["message"])
                self.assertIn(words, answer["message"])
                self.assertEqual(before["quiz"], world.quiz())
                self.assertEqual(before["page_revision"], world.page_revision())
                self.assertEqual(before["cards"], world.cards())
                self.assertEqual(files_before, files_in(world))
        self.assertEqual(1, world.quiz()["revision"])

    def test_one_word_change_through_the_dispatcher_still_emits_exactly_one_card(self):
        world = fx.World(self)
        payload = world.step_pages(command_id="p1", request_key="rp1")["details"]
        block_id, offset = world.word_spot(payload, 1, QUESTION_1)
        cards_before = len(world.cards())
        dispatcher = Dispatcher(world.store, world.clock, host=world.host, modules=[world.quizview])
        self.assertIn("quiz.change_text", dispatcher.no_model_commands())
        command = world.change_command(block_id, offset, QUESTION_1, "What suits you best?", origin=ORIGIN,
                                       command_id="dispatch-1", request_key="dispatch-rk-1")
        result = dispatcher.submit(command)
        self.assertEqual("done", result["state"], result["message"])
        self.assertEqual(cards_before + 1, len(world.cards()))
        self.assertEqual(2, len(world.cards("quiz")))
        self.assertEqual(2, len([event for event in world.store.events(fx.CLIENT, fx.RUN)
                                 if event["event_type"] == "step"]))
        self.assertEqual("What suits you best?", world.quiz()["body"]["questions"][0]["question"])


if __name__ == "__main__":
    unittest.main()
