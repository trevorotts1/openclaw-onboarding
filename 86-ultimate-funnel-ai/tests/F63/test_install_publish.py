"""F63-A4 and F63-A7: the quiz is installed through Skill 6 as a draft, publishing needs the owner's
approval, nothing is installed during the build, and the code goes in as one block or several in
plan order with the adding-up script after the screens and the path test run again on the joined blocks."""
from __future__ import annotations

import json
import re
import sys
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
TOOLS = HERE.parents[2] / "06-ghl-install-pages" / "tools"
for folder in (TOOLS / "playwright_recipes", TOOLS, HERE):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))

import _world as W  # noqa: E402
import skill6_playwright as skill6  # noqa: E402
from _node import run_paths_with_node  # noqa: E402
from ufa.core.contracts import records  # noqa: E402
from ufa.core.contracts.interfaces import Refusal  # noqa: E402
from ufa.journeys.quiz import rules  # noqa: E402
from ufa.studio.quizview import QuizView  # noqa: E402


def block_code(world, call):
    return (world.folder / call["inputs"]["file"]).read_bytes().decode("utf-8")


def expected_paths(world, record):
    table = record["body"]["answer_table"]
    out = []
    for path in rules.answer_paths(record["body"]["questions"]):
        key, link = rules.resolve_link(table, path)
        out.append({"key": key, "link": link})
    return out


class TestInstallAndPublishA4(unittest.TestCase):
    def test_the_build_installs_nothing_and_the_install_goes_through_skill6_as_a_draft(self):
        with W.World() as world:
            record = world.build()
            self.assertEqual([], world.fake.requests, "nothing is installed during the build")
            self.assertEqual([], world.host.children)
            revision = record["body"]["page_revision"]["revision"]
            result = world.quiz.install(W.CLIENT, W.RUN, funnel_name="Evening class", page_name="Quiz page",
                                        path="/quiz")
            records.check("result", result)
            self.assertEqual("done", result["state"], result["message"])
            self.assertFalse(result["details"]["published"])
            self.assertEqual((rules.QUIZ_PAGE_KEY, rules.VERSION, revision),
                             (result["details"]["page_key"], result["details"]["version"],
                              result["details"]["revision"]))
            self.assertEqual(1, len(result["details"]["blocks"]))
            calls = [call for call in world.install_click() if call["operation"] == "pages.install_code"]
            self.assertEqual(1, len(calls))
            inputs = calls[0]["inputs"]
            self.assertEqual(("quiz-page-b01", False, True),
                             (inputs["code_id"], inputs["append"], inputs["plain_names"]))
            operations = {call["operation"] for call in world.install_click()}
            self.assertNotIn("pages.install_embed", operations)
            self.assertEqual(3, len(set(inputs["seo"]["keywords"])), "Skill 6 takes no page with fewer")
            self.assertNotIn("vercel", json.dumps(world.fake.requests).lower())
            paste = world.host.fetch_file(W.CLIENT, W.RUN, record["body"]["page_revision"]["paste_ready_file"]).decode("utf-8")
            self.assertEqual(paste, block_code(world, calls[0]))

    def test_the_quizs_own_search_details_pass_skill_6s_real_job_check(self):
        one = [{"question": "Which are you?", "options": [{"label": "I work alone", "tag": "solo"}, {"label": "I make videos", "tag": "creators"}]}]
        for name, more in (("three questions", {}), ("one question, asked like the title", {"title": "Which Are You?", "questions": one}),
                           ("a long title and intro", {"title": ("Which evening class fits you " * 5).strip(), "intro": ("A few short questions for owners " * 8).strip()})):
            with self.subTest(name), W.World() as world:
                world.build(**more)
                result = world.quiz.install(W.CLIENT, W.RUN, funnel_name="Evening class", page_name="Quiz page")
                self.assertEqual("done", result["state"], result["message"])
                seo = next(call for call in world.install_click() if call["operation"] == "pages.install_code")["inputs"]["seo"]
                skill6.validate_job({"location_id": "LOC", "location_name": "Example Company",
                                     "start_url": "https://app.convertandflow.com/v2/location/LOC/funnels-websites/funnels",
                                     "steps": [{"id": "seo", "action": "seo", **seo}]}, HERE)

    def test_publishing_needs_the_owners_approval_and_then_publishes_the_installed_page(self):
        with W.World() as world:
            record = world.build()
            revision = record["body"]["page_revision"]["revision"]
            installed = world.quiz.install(W.CLIENT, W.RUN, funnel_name="Evening class", page_name="Quiz page")
            self.assertEqual("done", installed["state"], installed["message"])
            page_id = installed["details"]["page_id"]
            refused = world.quiz.publish(W.CLIENT, W.RUN, page_id=page_id, approval_refs=[])
            records.check("result", refused)
            self.assertEqual(("refused", "not_authorized"), (refused["state"], refused["failure_code"]))
            self.assertNotIn("publish_page", [request["op"] for request in world.fake.requests])
            self.assertIsNone(world.store.get(W.CLIENT, "skill06_publish", f"{W.RUN}:{rules.QUIZ_PAGE_KEY}:{rules.VERSION}:r{revision}"))
            world.approve_publish(revision=revision)
            published = world.quiz.publish(W.CLIENT, W.RUN, page_id=page_id, approval_refs=["approval-1"])
            records.check("result", published)
            self.assertEqual("done", published["state"], published["message"])
            self.assertTrue(published["details"]["address"].startswith("https://"))
            self.assertEqual(page_id, published["details"]["page_id"])
            self.assertIn("publish_page", [request["op"] for request in world.fake.requests])
            saved = world.store.get(W.CLIENT, "skill06_publish", f"{W.RUN}:{rules.QUIZ_PAGE_KEY}:{rules.VERSION}:r{revision}")
            self.assertTrue(saved["body"]["published"])
            self.assertEqual("approval-1", saved["body"]["approval_id"])

    def test_a_quiz_with_placeholder_words_is_neither_installed_nor_published(self):
        """F72-A4: a step added in the step view carries 'to be written' words; Skill 6 is never asked."""
        with W.World() as world:
            quiz = world.build()
            scope = {key: quiz[key] for key in records.SCOPE}
            added = QuizView(world.store, world.host, world.now).handle(records.new(
                "command", **scope, command_id="add-1", request_key="add-1", source_channel="chat",
                principal={"kind": "owner", "id": "owner-1"}, binding_id=W.BINDING, action="quiz.add_step",
                target={"kind": "quiz", "id": quiz["record_id"]}, expected_revision=quiz["revision"],
                inputs={"page": quiz["record_id"], "revision": quiz["revision"], "block_id": "q2"}, approval_refs=[]))
            self.assertEqual("done", added["state"], added["message"])
            self.assertTrue(added["details"]["publish_blocked"])
            refused = world.quiz.install(W.CLIENT, W.RUN, funnel_name="Evening class", page_name="Quiz page")
            records.check("result", refused)
            self.assertEqual("refused", refused["state"], refused["message"])
            self.assertIn("to be written", refused["message"])
            self.assertEqual([], world.fake.requests)

            # One that was installed before this rule existed is still not published, even with the owner's yes.
            with mock.patch("ufa.adapters.skill06.module.PLACEHOLDER_WORDS", re.compile(r"(?!)")):
                installed = world.quiz.install(W.CLIENT, W.RUN, funnel_name="Evening class", page_name="Quiz page")
            self.assertEqual("done", installed["state"], installed["message"])
            world.approve_publish(revision=added["details"]["page_revision"])
            refused = world.quiz.publish(W.CLIENT, W.RUN, page_id=installed["details"]["page_id"],
                                         approval_refs=["approval-1"])
            records.check("result", refused)
            self.assertEqual("refused", refused["state"], refused["message"])
            self.assertIn("to be written", refused["message"])
            self.assertNotIn("publish_page", [request["op"] for request in world.fake.requests])

    def test_install_and_publish_need_the_offered_quiz_and_refuse_when_there_is_none(self):
        with W.World() as world:
            with self.assertRaises(Refusal) as caught:
                world.quiz.install(W.CLIENT, W.RUN, funnel_name="Evening class", page_name="Quiz page")
            self.assertIn("no quiz has passed", str(caught.exception))
            with self.assertRaises(Refusal) as caught:
                world.quiz.publish(W.CLIENT, W.RUN, page_id="page-1")
            self.assertIn("no quiz has passed", str(caught.exception))
            self.assertEqual([], world.fake.requests)


class TestCodeBlocksA7(unittest.TestCase):
    def test_a_small_quiz_goes_in_as_one_code_block_and_its_paths_agree_after_joining(self):
        with W.World() as world:
            record = world.build()
            self.assertEqual(1, len(record["body"]["blocks"]))
            self.assertEqual("quiz-page-b01", record["body"]["blocks"][0]["name"])
            installed = world.quiz.install(W.CLIENT, W.RUN, funnel_name="Evening class", page_name="Quiz page")
            self.assertEqual("done", installed["state"], installed["message"])
            calls = [call for call in world.install_click() if call["operation"] == "pages.install_code"]
            joined = "".join(block_code(world, call) for call in calls)
            paste = world.host.fetch_file(W.CLIENT, W.RUN, record["body"]["page_revision"]["paste_ready_file"]).decode("utf-8")
            self.assertEqual(paste, joined)
            self.assertLess(joined.rfind("</section>"), joined.find("<script"))
            paths = rules.answer_paths(record["body"]["questions"])
            got = run_paths_with_node(joined, paths)
            if got is None:
                self.fail("script not run")
            self.assertEqual(expected_paths(world, record), got)

    def test_a_big_quiz_is_cut_into_several_code_blocks_in_plan_order_and_every_path_agrees_on_them_joined(self):
        with W.World() as world:
            questions = []
            for number in range(1, 200):
                tag = "solo" if number % 2 == 1 else "creators"
                questions.append({
                    "question": f"Question {number}: " + "x" * 250,
                    "options": [{"label": f"Answer {number}: " + "y" * 250, "tag": tag}]})
            questions.append({
                "question": "Last question: " + "z" * 250,
                "options": [{"label": "Pick solo: " + "s" * 250, "tag": "solo"},
                            {"label": "Pick creators: " + "c" * 250, "tag": "creators"}]})
            record = world.build(questions=questions)
            body = record["body"]
            self.assertEqual(2, body["path_count"])
            self.assertGreater(len(body["blocks"]), 1, "the planted quiz is too big for one code block")
            paste = world.host.fetch_file(W.CLIENT, W.RUN, body["page_revision"]["paste_ready_file"]).decode("utf-8")
            self.assertGreater(len(paste.encode("utf-8")), 180 * 1024)
            installed = world.quiz.install(W.CLIENT, W.RUN, funnel_name="Evening class", page_name="Big quiz")
            self.assertEqual("done", installed["state"], installed["message"])
            calls = [call for call in world.install_click() if call["operation"] == "pages.install_code"]
            self.assertEqual(len(body["blocks"]), len(calls))
            self.assertEqual([block["name"] for block in body["blocks"]], [call["inputs"]["code_id"] for call in calls])
            self.assertEqual(["quiz-page-b01", "quiz-page-b02"], [call["inputs"]["code_id"] for call in calls])
            self.assertEqual([False] + [True] * (len(calls) - 1), [call["inputs"]["append"] for call in calls])
            for call in calls:
                self.assertTrue(call["inputs"]["plain_names"])
            joined = "".join(block_code(world, call) for call in calls)
            self.assertEqual(paste, joined)
            self.assertLess(joined.rfind("</section>"), joined.find("<script"))
            self.assertNotIn("vercel", joined.lower())
            self.assertNotIn("install_embed", json.dumps(world.fake.requests).lower())
            operations = {call["operation"] for call in world.install_click()}
            self.assertNotIn("pages.install_embed", operations)
            paths = rules.answer_paths(body["questions"])
            expected = expected_paths(world, record)
            self.assertEqual({"solo", rules.DEFAULT_KEY}, {item["key"] for item in expected})
            got = run_paths_with_node(joined, paths)
            if got is None:
                self.fail("script not run")
            self.assertEqual(expected, got)
            self.assertEqual({"solo", rules.DEFAULT_KEY}, {item["key"] for item in got})


if __name__ == "__main__":
    unittest.main()
