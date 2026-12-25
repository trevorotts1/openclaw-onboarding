"""F22-A1: CTA, terms, image, form, voice alternatives and proof match the promise."""
import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import rig  # noqa: E402
from ufa.adapters.skill71 import promise, question_block  # noqa: E402
from ufa.core.contracts import tables  # noqa: E402


def brief(**over):
    value = copy.deepcopy(tables.examples()["shapes"]["ad_match_brief"])
    value.update(over)
    return value


def offer(**over):
    value = copy.deepcopy(tables.examples()["shapes"]["offer"])
    value.update(over)
    return value


def body(**over):
    return {"form_id": None, **over}


class TestEachElementMatchesThePromise(unittest.TestCase):
    def setUp(self):
        self.destination = rig.destination_record()

    def test_a_matching_page_has_no_problem(self):
        self.assertEqual([], promise.check(rig.FIXTURE_HTML, body(), brief(), offer(), self.destination))

    def test_cta(self):
        problems = promise.check(rig.FIXTURE_HTML, body(), brief(), offer(primary_action="Buy now"), self.destination)
        self.assertTrue(any(p.startswith("CTA:") for p in problems), problems)
        changed = rig.FIXTURE_HTML.replace('href="#signup">Register</a>', 'href="#signup">Buy now</a>')
        self.assertEqual([], promise.check(changed, body(), brief(), offer(primary_action="Buy now"), self.destination))
        bare = rig.FIXTURE_HTML.replace('class="sl-cta sl-opening-button"', 'class="sl-opening-button"')
        self.assertTrue(any(p.startswith("CTA:") and "no call to action" in p
                            for p in promise.check(bare, body(), brief(), offer(), self.destination)))

    def test_terms(self):
        problems = promise.check(rig.FIXTURE_HTML, body(), brief(terms="Free to join; cancel any time."), offer(), self.destination)
        self.assertTrue(any(p.startswith("terms:") for p in problems), problems)
        html = rig.FIXTURE_HTML.replace("Free to join.", "Free to join; cancel any time.")
        self.assertEqual([], promise.check(html, body(), brief(terms="Free to join; cancel any time."), offer(), self.destination))

    def test_image(self):
        other = brief(image={"media_id": "media-9", "file": "runs/run-a/pictures/ad-9.png",
                             "sha256": "0" * 64, "address": "https://media.example.com/ad-9.png"})
        problems = promise.check(rig.FIXTURE_HTML, body(), other, offer(), self.destination)
        self.assertTrue(any(p.startswith("image:") for p in problems), problems)
        self.assertFalse(any(p.startswith("image:") for p in promise.check(rig.FIXTURE_HTML, body(), brief(), offer(), self.destination)))

    def test_form(self):
        problems = promise.check(rig.FIXTURE_HTML, body(form_id="form-9"), brief(), offer(), self.destination)
        self.assertTrue(any(p.startswith("form:") and "form-9" in p for p in problems), problems)
        self.assertEqual([], promise.check(rig.FIXTURE_HTML, body(form_id="signup"), brief(), offer(), self.destination))
        no_form = rig.FIXTURE_HTML.replace("<form", "<div").replace("</form>", "</div>")
        self.assertTrue(any(p.startswith("form:") and "lead form" in p
                            for p in promise.check(no_form, body(), brief(), offer(), self.destination)))
        plan = {"action": {"type": "form", "target": "form-9"}, "form": {"fields": ["first_name", "email", "extra_field"]}}
        problems = promise.check(rig.FIXTURE_HTML, body(), brief(), offer(), self.destination, plan)
        self.assertTrue(any("form-9" in p for p in problems), problems)
        self.assertTrue(any("extra_field" in p for p in problems), problems)

    def test_the_promise_must_stand_in_the_first_section_word_for_word(self):
        html = rig.FIXTURE_HTML.replace("Outline your book in one evening.", "Write your book tonight.")
        problems = promise.check(html, body(), brief(), offer(), self.destination)
        self.assertTrue(any(p.startswith("promise:") for p in problems), problems)
        moved = html.replace("Save your seat", "Outline your book in one evening.")
        self.assertTrue(any(p.startswith("promise:") for p in promise.check(moved, body(), brief(), offer(), self.destination)))

    def test_voice_alternatives_are_plain_approved_tagged_links(self):
        block = question_block.render("Which sounds most like you?", [
            {"label": "I work alone", "address": "https://www.example.com/solo?aud=solo&pick=1"},
            {"label": "I make videos", "address": "https://www.example.com/creators?aud=creators&pick=1"}])
        good, _ = question_block.insert_after_first_section(rig.FIXTURE_HTML, block)
        self.assertEqual([], promise.check(good, body(), brief(), offer(), self.destination))
        unapproved = good.replace("aud=creators", "aud=nobody")
        problems = promise.check(unapproved, body(), brief(), offer(), self.destination)
        self.assertTrue(any(p.startswith("voice alternatives:") and "nobody" in p for p in problems), problems)
        no_pick = good.replace("&amp;pick=1", "")
        problems = promise.check(no_pick, body(), brief(), offer(), self.destination)
        self.assertTrue(any(p.startswith("voice alternatives:") for p in problems), problems)

    def test_proof_is_only_real_supplied_proof(self):
        strip = ('<section data-block="proof-strip"><p>Over 2,000 students</p></section>')
        html = rig.FIXTURE_HTML.replace("</body>", strip + "</body>")
        problems = promise.check(html, body(), brief(), offer(), self.destination)
        self.assertTrue(any(p.startswith("proof:") and "no supplied proof" in p for p in problems), problems)
        self.assertEqual([], promise.check(html, body(), brief(), offer(), self.destination,
                                           {"proof_strip": {"after_section": "10"}}))
        confirmed = offer(facts=[{"name": "proof", "value": "Over 2,000 students",
                                  "source": "https://www.example.com/class", "state": "confirmed"}])
        self.assertEqual([], promise.check(html, body(), brief(), confirmed, self.destination))
        missing = html.replace("Over 2,000 students", "Something else")
        problems = promise.check(missing, body(), brief(), confirmed, self.destination)
        self.assertTrue(any(p.startswith("proof:") and "Over 2,000 students" in p for p in problems), problems)
        unconfirmed = offer(facts=[{"name": "proof", "value": "Over 9,000 students",
                                    "source": "https://www.example.com/class", "state": "unconfirmed"}])
        strip_only = html.replace("Over 2,000 students", "Over 9,000 students")
        problems = promise.check(strip_only, body(), brief(), unconfirmed, self.destination)
        self.assertTrue(any(p.startswith("proof:") and "no supplied proof" in p for p in problems), problems)

    def test_proof_confirmed_tells_the_check_proof_exists_without_the_offers_words(self):
        strip = '<section data-block="proof-strip"><p>Over 2,000 students</p></section>'
        html = rig.FIXTURE_HTML.replace("</body>", strip + "</body>")
        self.assertEqual([], promise.check(html, body(), None, None, self.destination, None, proof_confirmed=True))
        problems = promise.check(html, body(), None, None, self.destination, None)
        self.assertTrue(any(p.startswith("proof:") and "no supplied proof" in p for p in problems), problems)

    def test_an_owner_who_says_there_is_no_proof_has_given_none(self):
        said = lambda value: offer(facts=[{"name": "proof", "value": value, "source": "the owner", "state": "confirmed"}])
        for none in ("none yet", "None yet.", "none", "No", "n/a", "not applicable", "nothing"):
            with self.subTest(none):
                self.assertEqual([], promise.confirmed_proof(said(none)))
                self.assertEqual([], promise.check(rig.FIXTURE_HTML, body(), brief(), said(none), self.destination))
        for given in ("Ana finished in two weeks.", "No other class kept me going."):
            with self.subTest(given):
                problems = promise.check(rig.FIXTURE_HTML, body(), brief(), said(given), self.destination)
                self.assertTrue(any(p.startswith("proof:") and given in p for p in problems), problems)


class TestTheBuildRefusesAPageThatDoesNotMatch(unittest.TestCase):
    def test_a_mismatched_page_is_not_finished_and_names_the_line(self):
        html = rig.FIXTURE_HTML.replace('href="#signup">Register</a>', 'href="#signup">Buy now</a>')
        r = rig.Rig(self, html=html)
        result = r.adapter.handle(rig.fresh_command("page.build"))
        self.assertEqual(("failed", "check_failed"), (result["state"], result["failure_code"]))
        self.assertIn("does not match its promise", result["message"])
        self.assertTrue(any("CTA:" in line for line in result["details"]["mismatches"]))
        self.assertEqual([], r.card_events(), "no finished page card")
        stored = r.store.get("client-a", "page_revision", "run-a:solo:A", revision=2)
        self.assertEqual("passed", stored["body"]["look_receipt"]["status"])

    def test_terms_from_the_brief_must_stand_on_the_page(self):
        r = rig.Rig(self)
        command = rig.fresh_command("page.build")
        command["inputs"]["ad_match_brief"] = brief(terms="Free to join; cancel any time.")
        result = r.adapter.handle(command)
        self.assertEqual(("failed", "check_failed"), (result["state"], result["failure_code"]))
        self.assertTrue(any(line.startswith("terms:") for line in result["details"]["mismatches"]))
        self.assertEqual([], r.card_events())


if __name__ == "__main__":
    unittest.main()
