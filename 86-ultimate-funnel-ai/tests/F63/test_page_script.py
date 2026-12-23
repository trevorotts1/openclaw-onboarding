"""F63-A5: every answer path is played through the engine's own rule and through the saved page's own
script run by Node; both must end at the link for exactly one approved tag or at the default, and agree."""
from __future__ import annotations

import contextlib
import io
import json
import shutil
import sys
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import _world as W  # noqa: E402
from _node import scripts_from, run_paths_with_node  # noqa: E402
from ufa.core.contracts.interfaces import Refusal  # noqa: E402
from ufa.journeys.quiz import rules  # noqa: E402


def saved_page(world, record):
    body = record["body"]
    page_ref = body["page_revision"]
    stored = world.store.get(W.CLIENT, "page_revision", page_ref["record_id"], revision=page_ref["revision"])
    return (world.host.fetch_file(W.CLIENT, W.RUN, stored["body"]["html_file"]).decode("utf-8"),
            world.host.fetch_file(W.CLIENT, W.RUN, stored["body"]["paste_ready_file"]).decode("utf-8"),
            stored["body"])


class TestAnswerPathsTwiceA5(unittest.TestCase):
    def test_every_answer_path_agrees_between_the_engine_rule_and_the_saved_pages_script(self):
        with W.World() as world:
            record = world.build()
            page_html, paste_ready, _body = saved_page(world, record)
            table = record["body"]["answer_table"]
            paths = rules.answer_paths(record["body"]["questions"])
            expected = []
            for path in paths:
                key, link = rules.resolve_link(table, path)
                expected.append({"key": key, "link": link})
            self.assertEqual(12, len(expected))
            self.assertEqual({rules.DEFAULT_KEY, "solo", "creators"}, {item["key"] for item in expected})
            for code, label in ((page_html, "the saved page"), (paste_ready, "the paste-ready code")):
                got = run_paths_with_node(code, paths)
                if got is None:
                    self.fail("script not run")
                self.assertEqual(expected, got, label)
                for item in got:
                    self.assertIn(item["key"], {"solo", "creators", rules.DEFAULT_KEY})
                    self.assertEqual(record["body"]["result_links"][item["key"]], item["link"])
            # The choice never depends on a Skill 6 tool: nothing was installed or sent through Skill 6.
            self.assertEqual([], world.fake.requests)
            self.assertEqual([], world.host.children)
            _data, logic = scripts_from(page_html)
            self.assertNotIn("ghl", logic.lower())
            self.assertNotIn("skill", logic.lower())

    def test_a_saved_script_with_an_optional_question_and_a_tie_agrees_with_the_engine(self):
        with W.World() as world:
            questions = [
                {"question": "Which sounds most like you?", "options": [
                    {"label": "I work alone", "tag": "solo"}, {"label": "I make videos", "tag": "creators"}]},
                {"question": "What do you need most right now?", "options": [
                    {"label": "A simpler plan", "tag": "creators"}, {"label": "More visibility", "tag": "solo"}]},
                {"question": "How soon do you want to start?", "required": False, "options": [
                    {"label": "This week", "tag": "creators"}, {"label": "When I am ready", "tag": "solo"}]},
            ]
            record = world.build(questions=questions)
            page_html, _paste, _body = saved_page(world, record)
            table = record["body"]["answer_table"]
            paths = rules.answer_paths(record["body"]["questions"])
            self.assertEqual(12, len(paths))
            expected = []
            for path in paths:
                key, link = rules.resolve_link(table, path)
                expected.append({"key": key, "link": link})
            got = run_paths_with_node(page_html, paths)
            if got is None:
                self.fail("script not run")
            self.assertEqual(expected, got)
            self.assertIn({"key": rules.DEFAULT_KEY, "link": "https://www.example.com/"}, got)
            self.assertIn({"key": "solo", "link": "https://www.example.com/solo?aud=solo&pick=1"}, got)
            self.assertIn({"key": "creators", "link": "https://www.example.com/creators?aud=creators&pick=1"}, got)

    def test_where_node_is_missing_the_test_prints_script_not_run(self):
        out = io.StringIO()
        with mock.patch("shutil.which", return_value=None), contextlib.redirect_stdout(out):
            result = run_paths_with_node("<html></html>", [], which=shutil.which)
        self.assertIsNone(result)
        self.assertIn("script not run", out.getvalue())


class TestEngineRuleRefusals(unittest.TestCase):
    def test_the_engine_rule_refuses_a_wrong_length_an_unknown_answer_or_a_required_skip(self):
        with W.World() as world:
            record = world.build()
            table = record["body"]["answer_table"]
            for answers in (["q1a"], ["q1a", "q2a", "q3a", "extra"], ["q1z", "q2a", None],
                            ["q1a", None, None], None):
                with self.subTest(answers=answers), self.assertRaises(Refusal):
                    rules.resolve_result(table, answers)
            tampered = json.loads(json.dumps(table))
            tampered["questions"][0]["options"][0]["tag"] = "unapproved"
            with self.assertRaises(Refusal):
                rules.resolve_result(tampered, ["q1a", "q2a", None])

    def test_the_plain_data_table_carries_only_ids_and_tags_not_the_answer_words(self):
        with W.World() as world:
            record = world.build()
            page_html, _paste, _body = saved_page(world, record)
            data_json, _logic = scripts_from(page_html)
            table = json.loads(data_json)
            self.assertEqual(record["body"]["answer_table"], table)
            for question in record["body"]["questions"]:
                for option in question["options"]:
                    self.assertNotIn(option["label"], data_json)
                    self.assertIn({"id": option["id"], "tag": option["tag"]},
                                  next(q for q in table["questions"] if q["id"] == question["id"])["options"])


if __name__ == "__main__":
    unittest.main()
