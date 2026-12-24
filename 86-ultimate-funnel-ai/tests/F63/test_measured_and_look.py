"""F63-A6: the quiz page and every result screen are drawn with the client's tokens and section
styles, pass the measured checks and the look-only look, and a quiz that has not passed is not offered."""
from __future__ import annotations

import copy
import html as html_lib
import re
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import _world as W  # noqa: E402
from ufa.core.contracts import records  # noqa: E402
from ufa.core.contracts.interfaces import NoClient, Refusal  # noqa: E402
from ufa.journeys.quiz import checks, page, rules  # noqa: E402


def links_of(body):
    return {"audiences": body["audiences"], "default": body["default"], "links": body["result_links"],
            "order": [row["tag"] for row in body["audiences"]]}


def rendered_from(world, record):
    body = record["body"]
    links = links_of(body)
    rendered = page.build_page(world.brand(), body["answer_table"], body["questions"], links,
                               body["title"], body["intro"])
    page_ref = body["page_revision"]
    stored = world.store.get(W.CLIENT, "page_revision", page_ref["record_id"], revision=page_ref["revision"])
    saved_html = world.host.fetch_file(W.CLIENT, W.RUN, stored["body"]["html_file"]).decode("utf-8")
    saved_paste = world.host.fetch_file(W.CLIENT, W.RUN, stored["body"]["paste_ready_file"]).decode("utf-8")
    return rendered, saved_html, saved_paste, links, stored


class TestTokensAndMeasuredChecksA6(unittest.TestCase):
    def test_the_quiz_page_and_every_result_screen_are_drawn_with_the_clients_tokens_and_section_styles(self):
        with W.World() as world:
            record = world.build()
            rendered, saved_html, saved_paste, links, stored = rendered_from(world, record)
            self.assertEqual(rendered["html"], saved_html)
            self.assertEqual(rendered["paste_ready"], saved_paste)
            self.assertEqual([], checks.measured_problems(rendered, record["body"]["questions"], links,
                                                          record["body"]["answer_table"]))
            token_css = rendered["token_css"]
            self.assertIn("--sl-color-accent: #AA8800;", token_css)
            self.assertIn("--sl-color-ground-dark: #101828;", token_css)
            self.assertIn("--sl-color-ground-light: #FAF6ED;", token_css)
            self.assertIn('--sl-font-body: "Test Sans Body";', token_css)
            sections = [_unescape(m) for m in re.findall(r"<section\b([^>]*)>", saved_html, re.I)]
            self.assertEqual(3 + 3, len(sections))  # the three questions + each result screen
            for attrs in sections:
                self.assertIn("sl-opening", attrs)
                self.assertIn("data-block=", attrs)
                self.assertIn("data-section=", attrs)
            results = [attrs for attrs in sections if "data-result=" in attrs]
            self.assertEqual(3, len(results))
            for attrs in results:
                self.assertIn('data-ground="ground_dark"', attrs)
            for key in ("solo", "creators", rules.DEFAULT_KEY):
                self.assertTrue(any(f'data-result="{key}"' in attrs for attrs in results), key)
                self.assertIn(record["body"]["result_links"][key], saved_html)
            for question in record["body"]["questions"]:
                self.assertIn(html_lib.escape(question["question"]), saved_html)
                for option in question["options"]:
                    self.assertIn(html_lib.escape(option["label"]), saved_html)
            # design record kept with the revision
            design = stored["body"]["design_record"]
            self.assertEqual(("single-question-card", "client-tokens", ["opening-question", "opening-result"]),
                             (design["layout"], design["direction"], design["sections"]))
            self.assertEqual(64, len(design["sha256"]))

    def test_a_second_brand_draws_the_same_quiz_with_its_own_tokens(self):
        with W.World() as world:
            first = world.build()
            first_tokens = rendered_from(world, first)[0]["token_css"]
            other = world.brand()
            other["brand_id"] = "TEST-ONLY-beta"
            other["palette"] = {"gold": "#224466", "navy": "#07131f", "cream": "#f4efe4"}
            with W.World() as world2:
                world2.brand_doc = other
                second = world2.build(questions=copy.deepcopy(W.QUESTIONS), title="Different client, same quiz")
                rendered2 = rendered_from(world2, second)[0]
                self.assertNotEqual(first_tokens, rendered2["token_css"])
                self.assertIn("--sl-color-accent: #224466;", rendered2["token_css"])
                self.assertNotIn("--sl-color-accent: #AA8800;", rendered2["token_css"])
                self.assertEqual([], checks.measured_problems(
                    rendered2, second["body"]["questions"], links_of(second["body"]),
                    second["body"]["answer_table"]))

    def test_the_measured_checks_fail_a_raw_colour_a_raw_size_a_bad_link_a_missing_screen_a_skipped_heading_and_an_outside_host(self):
        with W.World() as world:
            record = world.build()
            rendered, page_html, paste, links, _stored = rendered_from(world, record)
            questions = record["body"]["questions"]
            table = record["body"]["answer_table"]

            raw_colour = page_html.replace("gap: var(--sl-space-3);", "gap: var(--sl-space-3); color: #FF0000;", 1)
            self.assertTrue(any("raw colour" in line for line in checks.token_problems(raw_colour, rendered["token_css"])))
            raw_size = page_html.replace("gap: var(--sl-space-3);", "gap: 13px;", 1)
            self.assertTrue(any("raw size" in line for line in checks.token_problems(raw_size, rendered["token_css"])))
            missing_token = rendered["token_css"].replace("--sl-space-3: 0.75rem;", "")
            self.assertTrue(any("--sl-space-3" in line for line in checks.token_problems(page_html, missing_token)))
            low_contrast = re.sub(r"--sl-color-on-ground-light: #[0-9A-Fa-f]{6};",
                                  "--sl-color-on-ground-light: #FAF6ED;", rendered["token_css"])
            self.assertTrue(any("contrast" in line for line in checks.token_problems(page_html, low_contrast)))

            bad_links = copy.deepcopy(links)
            bad_links["links"]["solo"] += "&email=a%40b.example"
            self.assertTrue(any("more than the tag" in line for line in checks.link_problems(bad_links)))
            personal = copy.deepcopy(links)
            personal["links"]["solo"] = "https://www.example.com/solo?aud=solo&pick=1@x"
            self.assertTrue(checks.link_problems(personal))
            outside = page_html.replace("</body>", '<iframe src="https://vercel.app/x"></iframe></body>')
            self.assertTrue(any("vercel" in line or "iframe" in line for line in
                                checks.structure_problems(outside, paste, questions, links, table)))
            skipped = page_html.replace('<h2 class="sl-opening-support ufa-quiz-question">',
                                        '<h3 class="sl-opening-support ufa-quiz-question">', 1)
            self.assertTrue(any("skips a heading" in line for line in checks.heading_problems(skipped)))
            dropped = re.sub(r'<section[^>]*data-result="creators".*?</section>\n?', "", paste, flags=re.S)
            self.assertTrue(any("result screens" in line or "result link" in line for line in
                                checks.structure_problems(dropped, dropped, questions, links, table)))

            logic = re.search(r"<script>\n\(function \(\) \{.*?\}\)\(\);\n</script>", paste, re.S).group(0)
            moved = paste.replace(logic, "")
            at = moved.find("<section")
            moved = moved[:at] + logic + "\n" + moved[at:]
            self.assertTrue(any("before the screens" in line for line in
                                checks.structure_problems(moved, moved, questions, links, table)))


def _unescape(attrs_text):
    import html as h
    return h.unescape(attrs_text)


class TestLookOnlyAndOfferingA6(unittest.TestCase):
    def test_a_passing_look_offers_the_quiz_once_and_look_only_mode_is_used(self):
        with W.World() as world:
            record = world.build()
            body = record["body"]
            self.assertTrue(body["offered"])
            look_calls = [call for call in world.skill71.calls if call["action"] == "page.check"]
            self.assertEqual(1, len(look_calls))
            self.assertEqual((True, True), (look_calls[0]["inputs"]["with_look"], look_calls[0]["inputs"]["look_only"]))
            self.assertEqual((rules.QUIZ_PAGE_KEY, rules.VERSION),
                             (look_calls[0]["inputs"]["page_key"], look_calls[0]["inputs"]["version"]))
            kept = body["design"]["design_record"]["file"].removesuffix("design-record.json") + "words/copy/public-copy.md"
            words = world.host.fetch_file(W.CLIENT, W.RUN, kept).decode("utf-8").splitlines()
            for line in (body["title"], *(one["question"] for one in body["questions"]), *(o["label"] for one in body["questions"] for o in one["options"])):
                self.assertIn(line, words, "page.check holds the quiz to its own words, not the landing page's")
            page_ref = body["page_revision"]
            stored = world.store.get(W.CLIENT, "page_revision", page_ref["record_id"], revision=page_ref["revision"])
            self.assertEqual("passed", stored["body"]["look_receipt"]["status"])
            self.assertFalse(stored["body"]["needs_look"])
            cards = world.card_events()
            self.assertEqual(1, len(cards))
            card = cards[0]
            records.check("card_event", card)
            self.assertEqual(("quiz", "run-a:quiz", "draft"),
                             (card["card_kind"], card["record"]["id"], card["state"]))
            self.assertEqual(["Solo founders", "Creators"], card["content"]["choices"])
            self.assertEqual(record, world.quiz.quiz(W.CLIENT, W.RUN))
            self.assertIsNone(world.quiz.quiz("client-b", W.RUN))
            with self.assertRaises(NoClient):
                world.quiz.quiz("", W.RUN)

    def test_a_failing_look_does_not_offer_the_quiz(self):
        for status, words in (("failed", "not offered"), ("blocked", "not offered"),
                              ("no_answer", "did not finish (unknown)"), ("refused", "did not finish (failed)")):
            with self.subTest(status=status), W.World(look=status) as world:
                with self.assertRaises(Refusal) as caught:
                    world.build()
                message = str(caught.exception)
                self.assertIn(words, message)
                if status in ("failed", "blocked"):
                    self.assertIn("line 3 spacing is cramped", message)
                self.assertIsNone(world.quiz.quiz(W.CLIENT, W.RUN))
                self.assertEqual([], world.card_events())
                revisions = world.page_revisions("run-a:quiz-page:A")
                self.assertTrue(revisions)
                latest = world.store.get(W.CLIENT, "page_revision", "run-a:quiz-page:A")
                self.assertTrue(latest["body"]["needs_look"])
                if status in ("failed", "blocked"):
                    self.assertEqual(status, latest["body"]["look_receipt"]["status"])
                else:
                    self.assertIsNone(latest["body"]["look_receipt"])


if __name__ == "__main__":
    unittest.main()
