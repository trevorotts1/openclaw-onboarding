"""F63-A1, F63-A2 and F63-A3: the answer-to-audience table, result links, contact step and protected traits."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import _world as W  # noqa: E402
from ufa.adapters.forms.prerequisites import plan_digest as prerequisites_digest, zhc_field_key  # noqa: E402
from ufa.core.contracts import contract_tests, records  # noqa: E402
from ufa.core.contracts.interfaces import Conflict, Refusal  # noqa: E402
from ufa.journeys.forms import form_builder  # noqa: E402
from ufa.journeys.quiz import rules  # noqa: E402


class TestAnswerPathsA1(unittest.TestCase):
    def test_every_answer_path_ends_at_exactly_one_approved_tag_or_the_default(self):
        with W.World() as world:
            record = world.build()
            records.check("stored_record", record)
            self.assertEqual("quiz", record["kind"])
            body = record["body"]
            self.assertEqual(body["page_key"], rules.QUIZ_PAGE_KEY)
            table = body["answer_table"]
            paths = rules.answer_paths(body["questions"])
            self.assertEqual(12, len(paths))
            self.assertEqual(12, body["path_count"])
            self.assertEqual(len(paths), len(body["answer_paths"]))
            approved = {"solo", "creators"}
            seen = set()
            for path, row in zip(paths, body["answer_paths"]):
                self.assertEqual(path, row["answers"])
                key = rules.resolve_result(table, path)
                self.assertEqual(key, row["result"])
                self.assertIn(key, approved | {rules.DEFAULT_KEY})
                seen.add(key)
                found_key, link = rules.resolve_link(table, path)
                self.assertEqual(key, found_key)
                self.assertEqual(body["result_links"][key], link)
                if key == rules.DEFAULT_KEY:
                    self.assertEqual("https://www.example.com/", link)
                else:
                    page_key = "solo" if key == "solo" else "creators"
                    self.assertEqual(f"https://www.example.com/{page_key}?aud={key}&pick=1", link)
            self.assertEqual({"solo", "creators", rules.DEFAULT_KEY}, seen)

    def test_a_tie_for_the_highest_total_takes_the_default_and_so_does_no_answer(self):
        with W.World() as world:
            tied = [
                {"question": "Which sounds most like you?", "options": [
                    {"label": "I work alone", "tag": "solo"}, {"label": "I make videos", "tag": "creators"}]},
                {"question": "What do you need most right now?", "options": [
                    {"label": "A simpler plan", "tag": "creators"}, {"label": "More visibility", "tag": "solo"}]},
            ]
            record = world.build(questions=tied)
            table = record["body"]["answer_table"]
            for answers in (["q1a", "q2a"], ["q1b", "q2b"]):
                self.assertEqual(rules.DEFAULT_KEY, rules.resolve_result(table, answers), answers)
            self.assertEqual("solo", rules.resolve_result(table, ["q1a", "q2b"]))
            self.assertEqual("creators", rules.resolve_result(table, ["q1b", "q2a"]))

        with W.World() as world:
            optional = [{"question": "Which sounds most like you?", "required": False, "options": [
                {"label": "I work alone", "tag": "solo"}, {"label": "I make videos", "tag": "creators"}]}]
            record = world.build(questions=optional)
            table = record["body"]["answer_table"]
            self.assertEqual(rules.DEFAULT_KEY, rules.resolve_result(table, [None]))
            self.assertEqual("solo", rules.resolve_result(table, ["q1a"]))
            self.assertEqual("creators", rules.resolve_result(table, ["q1b"]))

    def test_a_highest_total_wins_and_the_engine_lists_every_path_of_an_optional_question(self):
        with W.World() as world:
            record = world.build()
            body = record["body"]
            table = body["answer_table"]
            self.assertEqual("solo", rules.resolve_result(table, ["q1a", "q2a", None]))
            self.assertEqual("creators", rules.resolve_result(table, ["q1b", "q2b", "q3a"]))
            self.assertEqual("solo", rules.resolve_result(table, ["q1a", "q2b", "q3b"]))
            optional_paths = [p for p in rules.answer_paths(body["questions"]) if p[0] == "q1a" and p[1] == "q2b"]
            self.assertEqual([["q1a", "q2b", None], ["q1a", "q2b", "q3a"], ["q1a", "q2b", "q3b"]], optional_paths)

    def test_an_unmapped_answer_refuses_the_build_and_nothing_is_stored(self):
        cases = (
            [{"question": "Which sounds most like you?", "options": [{"label": "I work alone"}]}],
            [{"question": "Which sounds most like you?", "options": [{"label": "I work alone", "tag": "nobody"}]}],
            [{"question": "Which sounds most like you?", "options": []}],
            [],
            [{"question": "Which sounds most like you?", "options": [{"label": "I work alone", "tag": "solo"}]},
             {"question": "Extra?", "options": ["not an object"]}],
        )
        for questions in cases:
            with self.subTest(questions=questions):
                with W.World() as world:
                    with self.assertRaises(Refusal) as caught:
                        world.build(questions=questions)
                    message = str(caught.exception)
                    self.assertTrue(any(words in message for words in (
                        "not mapped", "not an approved audience", "needs at least one answer",
                        "at least one question", "must be an object")), message)
                    self.assertIsNone(world.quiz.quiz(W.CLIENT, W.RUN))
                    self.assertEqual([], world.card_events())
                    self.assertEqual([], world.page_revisions())

    def test_an_unreachable_result_refuses_the_build(self):
        def no_solo(body):
            body["audiences"][0]["page_address"] = None

        def no_default(body):
            body["default_page"]["address"] = None

        def insecure(body):
            body["audiences"][1]["page_address"] = "http://www.example.com/creators"

        def disagree(body):
            body["destination"]["approved_tags"] = ["solo"]

        for change, words in ((no_solo, "unreachable"), (no_default, "default"), (insecure, "unreachable"),
                              (disagree, "disagree")):
            with self.subTest(words=words), W.World() as world:
                world.edit_plan(change)
                with self.assertRaises(Refusal) as caught:
                    world.build()
                self.assertIn(words, str(caught.exception))
                self.assertIsNone(world.quiz.quiz(W.CLIENT, W.RUN))

    def test_an_unreachable_audience_refuses_even_when_no_answer_maps_to_it(self):
        def no_creators(body):
            body["audiences"][1]["page_address"] = None

        with W.World() as world:
            world.edit_plan(no_creators)
            questions = [{"question": "Which sounds most like you?", "options": [
                {"label": "I work alone", "tag": "solo"}]}]
            with self.assertRaises(Refusal) as caught:
                world.build(questions=questions)
            self.assertIn("unreachable", str(caught.exception))
            self.assertIsNone(world.quiz.quiz(W.CLIENT, W.RUN))


class TestResultLinksA2(unittest.TestCase):
    def test_the_result_link_carries_only_the_tag_the_own_answer_mark_and_no_personal_detail(self):
        with W.World() as world:
            record = world.build()
            links = record["body"]["result_links"]
            for tag in ("solo", "creators"):
                parts = urlsplit(links[tag])
                self.assertEqual("https", parts.scheme)
                self.assertEqual("www.example.com", parts.netloc)
                self.assertNotIn("@", links[tag])
                self.assertEqual([("aud", tag), ("pick", "1")], parse_qsl(parts.query, keep_blank_values=True))
                self.assertEqual("", parts.fragment)
                self.assertNotIn("email", links[tag].lower())
                self.assertNotIn("phone", links[tag].lower())
                self.assertNotIn("visit_ref", links[tag])
            default = urlsplit(links[rules.DEFAULT_KEY])
            self.assertEqual(("https", "", ""), (default.scheme, default.query, default.fragment))
            self.assertEqual("https://www.example.com/", links[rules.DEFAULT_KEY])
            for path in rules.answer_paths(record["body"]["questions"]):
                _key, link = rules.resolve_link(record["body"]["answer_table"], path)
                self.assertIn(link, links.values())

    def test_the_quiz_asks_no_contact_details_and_the_form_step_saves_the_tag_once(self):
        with W.World() as world:
            record = world.build()
            body = record["body"]
            page_ref = body["page_revision"]
            stored = world.store.get(W.CLIENT, "page_revision", page_ref["record_id"], revision=page_ref["revision"])
            page_html = world.host.fetch_file(W.CLIENT, W.RUN, stored["body"]["html_file"]).decode("utf-8")
            paste = world.host.fetch_file(W.CLIENT, W.RUN, stored["body"]["paste_ready_file"]).decode("utf-8")
            for code in (page_html, paste):
                for tag in ("<form", "<input", "<textarea", "<select", "<button type=\"submit\""):
                    self.assertNotIn(tag, code.lower())
            step = body["contact_step"]
            self.assertTrue(step["asked_once"])
            self.assertEqual([{"key": "aud", "label": "Audience tag", "type": "hidden"}], step["form_fields"])
            self.assertEqual(("aud", "zhc_aud", "hidden", "contact"),
                             (step["tag_field"]["key"], step["tag_field"]["custom_field"],
                              step["tag_field"]["type"], step["tag_field"]["scope"]))
            # F24 takes the field and plans one custom field named zhc_aud.
            self.assertEqual("zhc_aud", zhc_field_key("aud"))
            command = contract_tests.command("form.prerequisites")
            command["target"] = {"kind": "form", "id": "run-a:solo"}
            command["inputs"] = {"page_key": "solo", "fields": step["form_fields"], "tags": []}
            digest = prerequisites_digest(command)
            self.assertEqual(64, len(digest))
            # F27 configures the landing page's form with the hidden aud field once, filled from the query key.
            plan = {"custom_fields": [
                {"key": "aud", "label": "Audience tag", "data_type": "TEXT", "field_key": "zhc_aud"},
                {"key": "visit_ref", "label": "Visit reference", "data_type": "TEXT", "field_key": "zhc_visit_ref"}]}
            fields = form_builder.configure_fields(plan, "solo", "A")
            aud_fields = [item for item in fields if item.get("field") == "Audience tag"]
            self.assertEqual(1, len(aud_fields))
            self.assertEqual(("aud", True, False), (aud_fields[0]["query_key"], aud_fields[0]["hidden"],
                                                  aud_fields[0]["required"]))
            self.assertNotIn("hidden_value", aud_fields[0])
            # Every result link carries the query key the form field reads, exactly once.
            for tag in ("solo", "creators"):
                query = parse_qsl(urlsplit(body["result_links"][tag]).query)
                self.assertEqual([("aud", tag), ("pick", "1")], query)
                self.assertEqual(1, sum(key == "aud" for key, _ in query))


class TestProtectedTraitsA3AndAnswerUse(unittest.TestCase):
    def test_no_question_or_answer_about_a_protected_trait_or_contact_is_allowed(self):
        bad_questions = (
            "What is your age?",
            "What is your gender?",
            "What is your race or ethnicity?",
            "What is your religion?",
            "Do you have a disability?",
            "What is your sexual orientation?",
            "What is your country of origin?",
            "Are you married?",
            "Are you a veteran?",
            "Do you have children?",
            "What is your email?",
            "What is your phone number?",
        )
        for text in bad_questions:
            with self.subTest(question=text), W.World() as world:
                questions = [{"question": text, "options": [{"label": "Yes", "tag": "solo"},
                                                             {"label": "No", "tag": "creators"}]}]
                with self.assertRaises(Refusal) as caught:
                    world.build(questions=questions)
                self.assertTrue("protected trait" in str(caught.exception)
                                or "contact details" in str(caught.exception), str(caught.exception))
                self.assertIsNone(world.quiz.quiz(W.CLIENT, W.RUN))
                self.assertEqual([], world.card_events())
        with W.World() as world:
            questions = [{"question": "Which group are you in?", "required": False, "options": [
                {"label": "I am a woman", "tag": "solo"}, {"label": "Prefer not to say", "tag": "creators"}]}]
            with self.assertRaises(Refusal) as caught:
                world.build(questions=questions)
            self.assertIn("protected trait", str(caught.exception))

    def test_an_answer_is_used_only_to_choose_the_page_and_for_the_owners_own_record(self):
        with W.World() as world:
            record = world.build()
            body = record["body"]
            self.assertEqual(12, len(body["answer_paths"]))
            self.assertTrue(all(set(row) == {"answers", "result"} for row in body["answer_paths"]))
            self.assertEqual(body["answer_paths"], rules.path_table(body["questions"], body["answer_table"]))
            page_ref = body["page_revision"]
            stored = world.store.get(W.CLIENT, "page_revision", page_ref["record_id"], revision=page_ref["revision"])
            page_html = world.host.fetch_file(W.CLIENT, W.RUN, stored["body"]["html_file"]).decode("utf-8")
            script = page_html.rsplit("<script>", 1)[1]
            for word in ("localStorage", "sessionStorage", "document.cookie", "fetch(", "XMLHttpRequest",
                         "sendBeacon", "WebSocket(", "history.pushState("):
                self.assertNotIn(word, script)
            # One quiz record and one card for the owner; nothing else is kept from a visitor's answers.
            self.assertEqual(1, len(world.store.find(W.CLIENT, "quiz", run_id=W.RUN)))
            events = world.store.events(W.CLIENT, W.RUN)
            self.assertEqual(["card"], [event["event_type"] for event in events])
            self.assertEqual("quiz", events[0]["card_kind"])
            for option in ("I work alone", "I make videos", "A simpler plan", "More visibility"):
                self.assertNotIn(option, records.canonical(events[0]))
            self.assertNotIn("I work alone", records.canonical(body["answer_table"]))


class TestBuildRepeatAndRefusals(unittest.TestCase):
    def test_the_same_request_returns_the_same_record_and_builds_once(self):
        with W.World() as world:
            first = world.build()
            calls = len(world.skill71.calls)
            revisions = len(world.page_revisions())
            second = world.build()
            self.assertEqual(first, second)
            self.assertEqual(calls, len(world.skill71.calls))
            self.assertEqual(revisions, len(world.page_revisions()))
            self.assertEqual(1, len(world.card_events()))
            with self.assertRaises(Conflict):
                world.build(questions=[{"question": "Another?", "options": [
                    {"label": "I work alone", "tag": "solo"}, {"label": "I make videos", "tag": "creators"}]}])
            self.assertEqual(first, world.quiz.quiz(W.CLIENT, W.RUN))

    def test_missing_plan_skill_brand_or_bad_words_refuse_before_any_look(self):
        with W.World() as world:
            with self.assertRaises(Refusal) as caught:
                world.quiz.build("client-b", W.RUN, questions=W.QUESTIONS, brand=world.brand())
            self.assertIn("page plan", str(caught.exception))
            with self.assertRaises(Refusal) as caught:
                world.build(brand=None)
            self.assertIn("brand", str(caught.exception))
            with self.assertRaises(Refusal) as caught:
                world.build(title="x" * 301)
            self.assertIn("title", str(caught.exception))
            with self.assertRaises(Refusal) as caught:
                world.build(intro="two\nlines")
            self.assertIn("intro", str(caught.exception))
            self.assertEqual([], world.skill71.calls)
            self.assertIsNone(world.quiz.quiz(W.CLIENT, W.RUN))
        with W.World() as world:
            world.quiz.skill71 = None
            with self.assertRaises(Refusal) as caught:
                world.build()
            self.assertIn("skill71", str(caught.exception))

    def test_a_measured_check_failure_refuses_before_the_look_and_keeps_no_quiz(self):
        from unittest import mock
        with W.World() as world:
            with mock.patch("ufa.journeys.quiz.module.checks.measured_problems", return_value=["planted measure fail"]):
                with self.assertRaises(Refusal) as caught:
                    world.build()
            self.assertIn("measured checks", str(caught.exception))
            self.assertIn("planted measure fail", str(caught.exception))
            self.assertEqual([], world.skill71.calls)
            self.assertEqual([], world.page_revisions())
            self.assertIsNone(world.quiz.quiz(W.CLIENT, W.RUN))
            self.assertEqual([], world.card_events())


if __name__ == "__main__":
    unittest.main()
